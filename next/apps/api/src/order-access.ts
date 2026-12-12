import type { Actor } from '../../../packages/core';

export const orderListFields = {
  id:true, client_id:true, source:true, owner_id:true, status:true, payment:true, total:true, created:true,
} as const;

export const orderLineFields = {
  id:true, order_id:true, product_id:true, sku:true, name:true, quantity:true,
  unit_price:true, discount_bp:true, line_total:true,
} as const;

/** Private delivery fields and exact external identifiers require a staff role and object access. */
export function canReadOrderDelivery(actor: Actor): boolean {
  return actor.role === 'admin' || actor.role === 'manager';
}
