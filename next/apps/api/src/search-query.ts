/** Local read filters must be bounded and representable as PostgreSQL UTF-8. */
export function searchQuery(raw:unknown,max=100,rawMax=max){
 if(raw===undefined)return '';
 if(typeof raw!=='string'||raw.length>rawMax||/[\u0000\uD800-\uDFFF]/u.test(raw))throw Error('Некорректный поиск');
 const value=raw.trim();
 if(value.length>max)throw Error('Некорректный поиск');
 return value;
}
export function searchId(value:string){return /^[1-9][0-9]{0,17}$/.test(value)?BigInt(value):null}
