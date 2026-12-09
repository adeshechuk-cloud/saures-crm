// Client-side estimate only. The server validates and prices every line at submission.
export type QuoteProduct={id:string;sku:string;name:string;retail:string;dealer:string;active:string};
export type QuoteLine={product:QuoteProduct;quantity:string;discount:string};
export type QuoteTier='retail'|'dealer';
export function discountBasisPoints(value:string):string{
 const s=value.trim().replace(',','.');
 if(!/^\d{1,3}(\.\d{1,2})?$/.test(s))throw Error('Скидка: от 0 до 100%, до двух знаков после запятой');
 const [whole,fraction='']=s.split('.');const n=BigInt(whole)*100n+BigInt(fraction.padEnd(2,'0'));
 if(n>10000n)throw Error('Скидка не может превышать 100%');return String(n);
}
export function estimateQuote(lines:QuoteLine[],tier:QuoteTier){
 if(tier!=='retail'&&tier!=='dealer')throw Error('Неизвестный тип цены');
 if(lines.length<1||lines.length>50)throw Error('Укажите 1–50 позиций');
 const ids=new Set<string>();let total=0n,approval=false;
 const items=lines.map(({product,quantity,discount})=>{
  if(!/^[1-9]\d{0,18}$/.test(product.id)||BigInt(product.id)>9223372036854775807n||ids.has(product.id))throw Error('Некорректный или повторный товар');
  ids.add(product.id);if(product.active!=='1')throw Error('Товар недоступен');
  if(!/^\d{1,5}$/.test(quantity)||BigInt(quantity)<1n||BigInt(quantity)>10000n)throw Error('Количество: целое число от 1 до 10 000');
  const discount_bp=discountBasisPoints(discount),bp=BigInt(discount_bp),price=product[tier];
  if(!/^\d{1,14}$/.test(price)||BigInt(price)>10000000000000n)throw Error('Некорректная цена');
  const lineTotal=(BigInt(price)*BigInt(quantity)*(10000n-bp)+5000n)/10000n;
  total+=lineTotal;approval ||= bp>1000n;if(total>10000000000000n)throw Error('Сумма вне диапазона');
  return {product_id:product.id,quantity:String(BigInt(quantity)),discount_bp,lineTotal:String(lineTotal)};
 });return {total:String(total),approval,items};
}
