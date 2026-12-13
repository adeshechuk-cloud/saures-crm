import { applyTransfer } from '../../../packages/core/synthetic-transfer';
import { currentRequestCorrelationId } from './request-evidence';

/** Synthetic HTTP adapter only; no route, role grant or live domain is enabled. */
type TransferArgs = Parameters<typeof applyTransfer>;
export function applyRequestTransfer(
  owner: TransferArgs[0], context: TransferArgs[1], plan: TransferArgs[2], key: TransferArgs[3],
) {
  const correlationId = currentRequestCorrelationId();
  if (!correlationId) throw Error('Active request correlation is required');
  return applyTransfer(owner, context, plan, key, correlationId);
}
