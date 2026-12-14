import { BadRequestException, ConflictException, Controller, ForbiddenException, Get, InternalServerErrorException, Param, Patch, Body, Req, UseGuards } from '@nestjs/common';
import { randomUUID } from 'node:crypto';
import { Database } from './db';
import { AuthGuard, Request } from './auth';
import { verifyWriteActor } from './domain-authority';
import { VERSIONED_API } from './openapi';
import { currentRequestCorrelationId } from './request-evidence';
import { coreModuleManifest, planModuleFlagChange } from '../../../packages/core/module-manifest';

type FlagRow = { version: bigint; module_id: string; enabled: boolean; mutable: boolean };
const manifestIds = new Set(coreModuleManifest.map(item => item.id));
const manifestById = new Map(coreModuleManifest.map(item => [item.id, item]));
function assertRegistry(rows: readonly FlagRow[]) {
  if (rows.length !== coreModuleManifest.length || rows.some(row =>
    !manifestIds.has(row.module_id) || manifestById.get(row.module_id)?.mutable !== row.mutable ||
    typeof row.enabled !== 'boolean')) {
    throw new InternalServerErrorException('Реестр модулей не согласован');
  }
}

function badRequest(message: string): never { throw new BadRequestException(message); }
function moduleId(value: unknown): string {
  if (typeof value !== 'string' || !manifestIds.has(value)) return badRequest('Неизвестный модуль');
  return value;
}
function command(value: unknown): { enabled: boolean; version: number; reason: string } {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return badRequest('Некорректная команда');
  const data = value as Record<string, unknown>;
  if (Object.keys(data).sort().join(',') !== 'enabled,reason,version' ||
      typeof data.enabled !== 'boolean' || !Number.isSafeInteger(data.version) || (data.version as number) < 1 ||
      typeof data.reason !== 'string' || !data.reason.trim() || data.reason.trim().length > 500 ||
      /[\u0000-\u001f\u007f]/.test(data.reason)) return badRequest('Некорректная команда');
  return { enabled: data.enabled, version: data.version as number, reason: data.reason.trim() };
}
function admin(request: Request) {
  if (request.actor.role !== 'admin') throw new ForbiddenException('Требуются права администратора');
}
function versionNumber(value: bigint): number {
  const number = Number(value);
  if (!Number.isSafeInteger(number) || number < 1) throw new InternalServerErrorException();
  return number;
}

@Controller(`${VERSIONED_API}/admin/modules`)
@UseGuards(AuthGuard)
export class ModuleFlagsController {
  constructor(private readonly db: Database) {}

  @Get()
  async list(@Req() request: Request) {
    admin(request);
    return this.db.$transaction(async tx => {
      await verifyWriteActor(tx, request);
      const rows = await tx.$queryRaw<FlagRow[]>`SELECT * FROM saures_core_dev.module_flag_snapshot()`;
      assertRegistry(rows);
      const version = versionNumber(rows[0].version);
      if (rows.some(row => row.version !== rows[0].version)) throw new InternalServerErrorException();
      return { version, modules: rows.map(row => ({ id: row.module_id, enabled: row.enabled, mutable: row.mutable })) };
    });
  }

  @Patch(':id')
  async update(@Req() request: Request, @Param('id') rawId: string, @Body() rawBody: unknown) {
    admin(request);
    const id = moduleId(rawId);
    const input = command(rawBody);
    const correlationId = currentRequestCorrelationId();
    if (!correlationId) throw new InternalServerErrorException('Не задан идентификатор запроса');
    try {
      return await this.db.$transaction(async tx => {
        await verifyWriteActor(tx, request);
        if (request.actor.role !== 'admin') throw new ForbiddenException();
        const rows = await tx.$queryRaw<FlagRow[]>`SELECT * FROM saures_core_dev.module_flag_snapshot()`;
        assertRegistry(rows);
        const versions = new Set(rows.map(row => row.version.toString()));
        if (versions.size !== 1) throw new InternalServerErrorException();
        const currentVersion = versionNumber(rows[0].version);
        let plan: ReturnType<typeof planModuleFlagChange>;
        try {
          plan = planModuleFlagChange(coreModuleManifest, {
            version: currentVersion,
            enabled: Object.fromEntries(rows.map(row => [row.module_id, row.enabled])),
          }, id, input.enabled, input.version, input.reason, { protectedUiActive: true });
        } catch (error) {
          const message = error instanceof Error ? error.message : 'Некорректная команда';
          if (message.includes('version conflict')) throw new ConflictException('Версия модуля изменилась. Обновите список.');
          if (message.includes('Auth while protected')) throw new ForbiddenException(message);
          if (message.includes('unavailable')) throw new ConflictException('Модуль недоступен');
          throw new BadRequestException(message);
        }
        const [updated] = await tx.$queryRaw<{version: bigint; module_id: string; enabled: boolean; audit_id: bigint}[]>`
          SELECT * FROM saures_core_dev.update_module_flag(
            ${id}, ${input.enabled}, ${input.version}, ${input.reason}, ${request.actor.id},
            ${request.digest}, ${correlationId}::uuid)`;
        if (!updated || versionNumber(updated.version) !== plan.state.version ||
            updated.module_id !== plan.audit.moduleId || updated.enabled !== plan.audit.enabled) {
          throw new InternalServerErrorException('Результат сохранения флага не совпадает с проверенным планом');
        }
        return { version: versionNumber(updated.version), module: { id: updated.module_id, enabled: updated.enabled }, auditId: String(updated.audit_id) };
      }, { isolationLevel: 'Serializable' });
    } catch (error) {
      const code = error && typeof error === 'object' && 'meta' in error
        ? String((error as {meta?: {code?: unknown}}).meta?.code ?? '') : '';
      if (code === '40001' || code === 'P2034') throw new ConflictException('Версия модуля изменилась. Обновите список.');
      if (code === '42501') throw new ForbiddenException('Доступ запрещён или сессия истекла');
      if (code === '22023') throw new BadRequestException('Некорректная команда модуля');
      if (code === '23514') throw new ConflictException('Изменение нарушает зависимости модулей');
      throw error;
    }
  }
}
