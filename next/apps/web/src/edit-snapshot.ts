// Preserve the exact server row, not UI defaults or draft-normalized values.
export type EditSnapshot=Record<string,string|null>;
export class ApiError extends Error{constructor(readonly status:number,readonly code:string|undefined,message:string){super(message);this.name='ApiError'}}
export function captureSnapshot(row:Record<string,unknown>,keys:readonly string[],nullable:readonly string[]=[]):EditSnapshot|null{
 const snapshot:EditSnapshot={};
 for(const key of keys){
  if(!Object.prototype.hasOwnProperty.call(row,key))return null;
  const value=row[key];
  if(typeof value==='string')snapshot[key]=value;
  else if(value===null&&nullable.includes(key))snapshot[key]=null;
  else return null;
 }
 return snapshot;
}
export function staleEditConflict(error:unknown,code:string){return error instanceof ApiError&&error.status===409&&error.code===code}
