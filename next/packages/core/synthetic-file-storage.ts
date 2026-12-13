import { createHash, createHmac, timingSafeEqual } from 'node:crypto';

export type FileManifest = Readonly<{
  id: string;
  version: number;
  scope: string;
  objectKey: string;
  storeVersion: string;
  bytes: number;
  sha256: string;
  detectedType: string;
  state: 'quarantine' | 'available' | 'deleted';
}>;

type FileRequest = Readonly<{
  id: string;
  version: number;
  /** From the authorized server context. */
  scope: string;
}>;

type StorageReader = (key: string, version: string, maximumBytes: number) => Promise<Uint8Array>;

function validateManifest(file: FileManifest, maximumBytes: number) {
  if (!file.id || !file.scope || !file.objectKey || !file.storeVersion ||
      !Number.isSafeInteger(file.version) || file.version < 1 ||
      !Number.isSafeInteger(file.bytes) || file.bytes < 1 ||
      !Number.isSafeInteger(maximumBytes) || file.bytes > maximumBytes ||
      !/^[0-9a-f]{64}$/.test(file.sha256)) {
    throw Error('Invalid file manifest');
  }
}

/** Offline integrity check. The reader must reject overflow rather than return a truncated object. */
export async function verifyStoredFile(
  file: FileManifest,
  maximumBytes: number,
  read: StorageReader,
): Promise<Buffer> {
  validateManifest(file, maximumBytes);
  const { objectKey, storeVersion, bytes, sha256 } = file;
  const object = await read(objectKey, storeVersion, bytes);
  if (object.byteLength !== bytes) throw Error('Stored length does not match manifest');
  const content = Buffer.from(object);
  if (createHash('sha256').update(content).digest('hex') !== sha256) {
    throw Error('Stored checksum does not match manifest');
  }
  return content;
}

/** Synthetic gateway boundary. Production object/field ACL is evaluated before this contract. */
export async function readSyntheticFile(
  file: FileManifest,
  request: FileRequest,
  policy: Readonly<{ types: readonly string[]; maximumBytes: number }>,
  read: StorageReader,
): Promise<Buffer> {
  if (file.id !== request.id || file.version !== request.version ||
      file.scope !== request.scope || file.state !== 'available' ||
      !policy.types.includes(file.detectedType)) {
    throw Error('File unavailable');
  }
  return verifyStoredFile(file, policy.maximumBytes, read);
}


export function validateSyntheticUpload(content: Uint8Array, declaredType: string, maximumBytes: number) {
  if (!Number.isSafeInteger(maximumBytes) || maximumBytes < 1 ||
      content.byteLength < 1 || content.byteLength > maximumBytes) {
    throw Error('File size is not allowed');
  }
  const decoded = new TextDecoder('utf-8', {fatal: true}).decode(content);
  if (declaredType !== 'text/plain' || /[<>]/.test(decoded) || /\p{C}/u.test(decoded.replace(/[\r\n\t]/g, ''))) {
    throw Error('File type is not allowed');
  }
  return { bytes: content.byteLength, sha256: createHash('sha256').update(content).digest('hex'), detectedType: 'text/plain' };
}

type ResolveAuthorized = (actor: string, id: string, version: number) => Promise<FileManifest | null>;

type LinkClaims = Readonly<{ actor: string; id: string; version: number; expires: number }>;

function validLinkClaims(claims: LinkClaims) {
  return /^[1-9][0-9]{0,18}$/.test(claims.actor) && /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(claims.id) &&
    Number.isSafeInteger(claims.version) && claims.version >= 1 && Number.isSafeInteger(claims.expires);
}

function linkSignature(key: Uint8Array, payload: string) {
  if (key.byteLength < 32) throw Error('Storage link key is too short');
  return createHmac('sha256', key).update('saures/file/download/v1:').update(payload).digest();
}

export async function issueSyntheticFileLink(
  key: Uint8Array, actor: string, id: string, version: number, now: number, ttl: number,
  resolveAuthorized: ResolveAuthorized,
) {
  const claims = {actor, id, version, expires: now + ttl};
  if (!Number.isSafeInteger(now) || !Number.isSafeInteger(ttl) || ttl < 1 || ttl > 300 ||
      !validLinkClaims(claims)) throw Error('File unavailable');
  const file = await resolveAuthorized(actor, id, version);
  if (!file || file.id !== id || file.version !== version || file.state !== 'available') {
    throw Error('File unavailable');
  }
  const payload = Buffer.from(JSON.stringify(claims)).toString('base64url');
  return payload + '.' + linkSignature(key, payload).toString('base64url');
}

/** A gateway capability, resolved against live object ACL on each download. */
export async function readSyntheticFileLink(
  key: Uint8Array, token: string, actor: string, now: number,
  resolveAuthorized: ResolveAuthorized,
  policy: Readonly<{types: readonly string[]; maximumBytes: number}>, read: StorageReader,
) {
  if (token.length > 512 || !/^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]{43}$/.test(token) || !Number.isSafeInteger(now)) {
    throw Error('File unavailable');
  }
  const [payload, signature] = token.split('.');
  const signed = Buffer.from(signature, 'base64url');
  if (signed.length !== 32 || signed.toString('base64url') !== signature ||
      !timingSafeEqual(linkSignature(key, payload), signed)) throw Error('File unavailable');
  const claims = JSON.parse(Buffer.from(payload, 'base64url').toString('utf8')) as LinkClaims;
  if (!validLinkClaims(claims) || claims.actor !== actor || now >= claims.expires || claims.expires > now + 300) {
    throw Error('File unavailable');
  }
  const file = await resolveAuthorized(actor, claims.id, claims.version);
  if (!file || !/^[0-9a-f]{32}$/.test(file.objectKey)) throw Error('File unavailable');
  return readSyntheticFile(file, {id: claims.id, version: claims.version, scope: file.scope}, policy, read);
}
