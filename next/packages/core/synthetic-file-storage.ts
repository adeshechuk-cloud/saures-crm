import { createHash } from 'node:crypto';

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
