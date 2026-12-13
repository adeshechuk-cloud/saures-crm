import {
  BadRequestException, Controller, ForbiddenException, Get, Query, Req, StreamableFile, UseGuards,
} from '@nestjs/common';
import { Prisma } from '@prisma/client';
import { zipSync, strToU8 } from 'fflate';
import { obj } from '../../../packages/core';
import { AuthGuard, type Request } from './auth';
import { Database } from './db';
import { verifyWriteActor } from './domain-authority';

const exportFields = { id: true, status: true, created: true, total: true } as const;
type ExportRow = Prisma.OrderGetPayload<{ select: typeof exportFields }>;
type Format = 'csv' | 'xlsx';
const rowLimit = 5000;
const xlsxContentType = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';

function exportFormat(raw: unknown): Format {
  try {
    const { format = 'csv' } = obj(raw, ['format']);
    if (format === 'csv' || format === 'xlsx') return format;
  } catch {
    // Do not allow report filters or column overrides on this bounded export.
  }
  throw new BadRequestException('Недопустимые параметры выгрузки');
}

// Spreadsheet importers may ignore leading whitespace and format characters.
const formulaLikeCsvHead = /^[\p{White_Space}\p{Cf}\u0000-\u001f\u007f]*[=+\-@＝＋－＠\t\r\n]/u;

function csvCell(value: string) {
  // Old imported text may be opened in a spreadsheet, so neutralize formula starters.
  const text = formulaLikeCsvHead.test(value) ? "'" + value : value;
  return '"' + text.replace(/"/g, '""') + '"';
}

function xmlText(value: string) {
  return value.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ufffe\uffff]/g, '')
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    // A character reference preserves CR through XML newline normalization.
    .replace(/\r/g, '&#13;');
}

const office = 'http://schemas.openxmlformats.org';
const rels = office + '/officeDocument/2006/relationships';
const pkg = office + '/package/2006/relationships';
const spreadsheet = office + '/spreadsheetml/2006/main';

export function serializeOrderExport(rows: readonly ExportRow[], format: Format): Buffer {
  // Explicitly construct cells. Excess or future fields on a row never reach the file.
  const cells = [['id','status','created','total_kopeks'],
    ...rows.map(row => [String(row.id),row.status,row.created,String(row.total)])];
  if (format === 'csv') return Buffer.from(cells.map(row=>row.map(csvCell).join(',')).join('\r\n')+'\r\n');

  // Inline strings preserve 64-bit IDs/amounts and cannot be interpreted as formulas.
  const data = cells.map((row,index)=>'<row r="'+(index+1)+'">'+row.map((value,column)=>
    '<c r="'+('ABCD'[column])+(index+1)+'" t="inlineStr"><is><t xml:space="preserve">'+
    xmlText(value)+'</t></is></c>').join('')+'</row>').join('');
  const files = {
    '[Content_Types].xml': '<Types xmlns="'+office+'/package/2006/content-types">'+
      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'+
      '<Default Extension="xml" ContentType="application/xml"/>'+
      '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'+
      '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>',
    '_rels/.rels': '<Relationships xmlns="'+pkg+'"><Relationship Id="rId1" Type="'+rels+
      '/officeDocument" Target="xl/workbook.xml"/></Relationships>',
    'xl/workbook.xml': '<workbook xmlns="'+spreadsheet+'" xmlns:r="'+rels+
      '"><sheets><sheet name="Orders" sheetId="1" r:id="rId1"/></sheets></workbook>',
    'xl/_rels/workbook.xml.rels': '<Relationships xmlns="'+pkg+'"><Relationship Id="rId1" Type="'+rels+
      '/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
    'xl/worksheets/sheet1.xml': '<worksheet xmlns="'+spreadsheet+'"><sheetData>'+data+'</sheetData></worksheet>',
  };
  return Buffer.from(zipSync(Object.fromEntries(Object.entries(files).map(([name, xml]) => [name, strToU8(xml)]))));
}

@Controller('api/pilot/exports')
@UseGuards(AuthGuard)
export class OrderExportController {
  constructor(private readonly db: Database) {}

  @Get('orders')
  async orders(@Req() request: Request, @Query() query: unknown) {
    if (process.env.SAURES_PILOT_DEMO !== '1' ||
        request.actor.role !== 'admin' ||
        process.env.SAURES_SYNTHETIC_EXPORT_USER_ID !== String(request.actor.id)) {
      throw new ForbiddenException();
    }
    const format = exportFormat(query);
    const payload = await this.db.$transaction(async tx => {
      await verifyWriteActor(tx, request);
      // Export permission is limited to the explicit synthetic actor's own rows.
      const rows = await tx.order.findMany({
        where: { owner_id: request.actor.id }, select: exportFields, orderBy: { id: 'asc' }, take: rowLimit+1,
      });
      if (rows.length > rowLimit || rows.some(row => row.status.length > 100 || row.created.length > 64)) {
        throw new BadRequestException('Превышен лимит выгрузки');
      }
      const data = serializeOrderExport(rows, format);
      await tx.pilotAudit.create({ data: { actor_id: request.actor.id, action: 'orders.export.'+format } });
      return data;
    },{isolationLevel:Prisma.TransactionIsolationLevel.ReadCommitted});
    return new StreamableFile(payload,{
      type:format==='csv'?'text/csv; charset=utf-8':xlsxContentType,
      disposition:'attachment; filename="orders.'+format+'"',
      length:payload.length,
    });
  }
}
