// Transport uses decimal strings for bigint IDs and money: no floating-point loss.
export type Client = {id:string;name:string;kind:string;city:string;status:string};
export type Product = {id:string;sku:string;name:string;category:string;retail:string;stock:string};
export type Order = {id:string;client_id:string;status:string;payment:string;total:string;created:string};
export type Summary = {mode:'demo';clients:string;products:string;orders:string;orderTotal:string};
export function decimal(value:bigint):string {return value.toString(10)}
export function rubles(kopecks:string):string {
 if (!/^-?\d+$/.test(kopecks)) throw new Error('Invalid money');
 const value=BigInt(kopecks), negative=value<0n, abs=negative?-value:value;
 return (negative?'-':'')+(abs/100n).toLocaleString('ru-RU')+','+(abs%100n).toString().padStart(2,'0')+' ₽';
}
export function pageNumber(raw:unknown, fallback:number, maximum:number):number {
 if(raw===undefined)return fallback;
 if(typeof raw!=='string'||!/^\d{1,9}$/.test(raw))throw new Error('Invalid pagination');
 const value=Number(raw);if(value<1||value>maximum)throw new Error('Invalid pagination');return value;
}
export * from './dashboard';
