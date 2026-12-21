import React,{useEffect,useState} from 'react';
import type {CustomFieldsRequester} from './custom-fields';
import {boardPath,initialFilter,formatPrice,vatText,type Board,type Column,type Price} from './catalog-pricing-data';
import {eligiblePrice,exactMinor,readPicker,productIdentityEligible} from './deal-items-data';
export type SelectedPrice={product:Board['rows'][number]['product'];column:Column;price:Price;unitMinor:string};

/** Reuse the actual server-scoped R25 catalog board. Selection is explicit;
 * a new query or page invalidates the previously selected catalog snapshot. */
export function DealProductPicker({request,token,disabled,vatBasis,onSelection}:{request:CustomFieldsRequester;token:string;disabled:boolean;vatBasis?:'included'|'excluded'|'none'|null;onSelection:(v:SelectedPrice|null)=>void}){
 const [input,setInput]=useState(''),[query,setQuery]=useState(''),[page,setPage]=useState(1),[rev,setRev]=useState(0),[board,setBoard]=useState<Board|null>(null),[productId,setProductId]=useState(''),[columnId,setColumnId]=useState(''),[error,setError]=useState(''),[loading,setLoading]=useState(true);
 useEffect(()=>{
  const a=new AbortController();setBoard(null);setLoading(true);setError('');setProductId('');setColumnId('');onSelection(null);
  request<unknown>(boardPath(page,query,'1',initialFilter),token,'GET',undefined,a.signal).then(raw=>{
   if(a.signal.aborted)return;const data=readPicker(raw,page);if(!data)throw Error('Каталог не подтверждён.');setBoard(data);
  }).catch(()=>{if(!a.signal.aborted)setError('Каталог товаров недоступен. Выберите товар после обновления.')}).finally(()=>{if(!a.signal.aborted)setLoading(false)});
  return()=>a.abort();
 },[request,token,query,page,rev,onSelection]);
 const row=board?.rows.find(r=>r.product.id===productId),choices=board?.columns.filter(c=>{const p=row?.prices.find(p=>p.column_id===c.id);return !!row&&productIdentityEligible(row.product)&&!!p&&eligiblePrice(c,p)&&(!vatBasis||c.vat_mode===vatBasis)})??[],chosen=choices.find(c=>c.id===columnId),price=row?.prices.find(p=>p.column_id===columnId);
 function search(){if(disabled||loading||input.trim()===query)return;onSelection(null);setProductId('');setColumnId('');setPage(1);setQuery(input.trim())}
 function selectProduct(id:string){if(disabled||loading)return;setProductId(id);setColumnId('');onSelection(null)}
 function selectColumn(id:string){if(disabled||loading)return;const c=choices.find(x=>x.id===id),p=row?.prices.find(x=>x.column_id===id),minor=p?exactMinor(p.amount):null;setColumnId(id);if(row&&c&&p&&minor!==null)onSelection({product:row.product,column:c,price:p,unitMinor:minor});else onSelection(null)}
 return <fieldset data-deal-item-picker disabled={disabled}>
  <legend>Выбор товара и действующей именованной цены</legend>
  <label>Поиск товара<input name="product_search" maxLength={100} value={input} disabled={loading} onChange={e=>setInput(e.target.value)} onKeyDown={e=>{if(e.key==='Enter'){e.preventDefault();search()}}}/></label>
  <button type="button" disabled={loading||input.trim()===query} onClick={search}>Найти товары</button><button type="button" disabled={loading} onClick={()=>{onSelection(null);setRev(n=>n+1)}}>Обновить товары</button>
  {loading&&<p role="status">Загрузка товаров…</p>}{error&&<p role="alert">{error}</p>}
  <label>Товар<select name="product_id" value={productId} disabled={loading||!board} onChange={e=>selectProduct(e.target.value)}><option value="">Выберите товар</option>{board?.rows.map(r=><option key={r.product.id!} value={r.product.id!}>{r.product.sku} · {r.product.name}</option>)}</select></label>
  {board&&<div className="inline"><button type="button" disabled={loading||page===1} onClick={()=>{onSelection(null);setPage(n=>n-1)}}>Назад</button><span>Страница {page}</span><button type="button" disabled={loading||!board.has_more} onClick={()=>{onSelection(null);setPage(n=>n+1)}}>Далее</button></div>}
  <label>Колонка цены<select name="price_column_id" value={columnId} disabled={loading||!row} onChange={e=>selectColumn(e.target.value)}><option value="">Выберите колонку</option>{choices.map(c=><option key={c.id} value={c.id}>{c.label} · {formatPrice(row!.prices.find(p=>p.column_id===c.id)!.amount,c.currency)}</option>)}</select></label>
  {row&&!choices.length&&<p role="status">{!productIdentityEligible(row.product)?'SKU или название товара не подходят для сохранения снимка.':'Нет действующей цены в RUB с совместимым режимом НДС, точно представимой в копейках.'} Прежние розничные или дилерские поля/пустые цены не подставляются.</p>}
  {chosen&&price&&<p>Выбранная цена: {formatPrice(price.amount,chosen.currency)} · {vatText(chosen)} · дата {price.effective_date} · источник {price.source_label??'—'}. Сервер повторно проверит цену и её ревизию при сохранении.</p>}
 </fieldset>
}
