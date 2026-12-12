import {
  createCipheriv, createDecipheriv, createHmac, randomBytes, timingSafeEqual,
} from 'node:crypto';

export type EncryptedFactor = { key_version: string; encrypted_factor: string };

const base32 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';

export function displayFactor(secret: Buffer) {
  let result = '';
  let value = 0;
  let bits = 0;
  for (const byte of secret) {
    value = (value << 8) | byte;
    bits += 8;
    while (bits >= 5) {
      bits -= 5;
      result += base32[(value >>> bits) & 31];
    }
  }
  if (bits) result += base32[(value << (5 - bits)) & 31];
  return result;
}

export function totp(secret: Buffer, step: bigint) {
  const message = Buffer.alloc(8);
  message.writeBigUInt64BE(step);
  const digest = createHmac('sha1', secret).update(message).digest();
  const offset = digest[digest.length - 1] & 15;
  return String((digest.readUInt32BE(offset) & 0x7fffffff) % 1000000).padStart(6, '0');
}

export function freshTotpStep(secret: Buffer, code: string, lastStep: bigint, now = Date.now()) {
  if (!/^\d{6}$/.test(code)) return null;
  const current = BigInt(Math.floor(now / 30000));
  const input = Buffer.from(code);
  for (const step of [current, current - 1n, current + 1n]) {
    if (step >= 0n && step > lastStep && timingSafeEqual(input, Buffer.from(totp(secret, step)))) return step;
  }
  return null;
}

export class FactorKeyring {
  constructor(private readonly current: string, private readonly keys: Map<string, Buffer>) {}

  static fromEnvironment(env: NodeJS.ProcessEnv) {
    const encoded: unknown = JSON.parse(env.SAURES_SYNTHETIC_AUTH_KEYS ?? '{}');
    const current = env.SAURES_SYNTHETIC_AUTH_KEY_VERSION;
    if (!encoded || typeof encoded !== 'object' || Array.isArray(encoded) || !current) {
      throw Error('Synthetic Auth keyring is incomplete');
    }
    const keys = new Map<string, Buffer>();
    for (const [version, key] of Object.entries(encoded)) {
      if (!/^[A-Za-z0-9_-]{1,32}$/.test(version) || typeof key !== 'string' || !/^[0-9a-f]{64}$/.test(key)) {
        throw Error('Synthetic Auth keyring is invalid');
      }
      keys.set(version, Buffer.from(key, 'hex'));
    }
    if (!keys.has(current)) throw Error('Synthetic Auth keyring has no active version');
    return new FactorKeyring(current, keys);
  }

  encrypt(userId: bigint, secret: Buffer): EncryptedFactor {
    const nonce = randomBytes(12);
    const cipher = createCipheriv('aes-256-gcm', this.keys.get(this.current)!, nonce);
    cipher.setAAD(Buffer.from(`saures-pilot-totp:${userId}:${this.current}`));
    const ciphertext = Buffer.concat([cipher.update(secret), cipher.final()]);
    return {
      key_version: this.current,
      encrypted_factor: Buffer.concat([nonce, cipher.getAuthTag(), ciphertext]).toString('base64url'),
    };
  }

  decrypt(userId: bigint, value: EncryptedFactor) {
    const key = this.keys.get(value.key_version);
    if (!key) throw Error('Synthetic Auth factor key unavailable');
    const bytes = Buffer.from(value.encrypted_factor, 'base64url');
    const decipher = createDecipheriv('aes-256-gcm', key, bytes.subarray(0, 12));
    decipher.setAAD(Buffer.from(`saures-pilot-totp:${userId}:${value.key_version}`));
    decipher.setAuthTag(bytes.subarray(12, 28));
    return Buffer.concat([decipher.update(bytes.subarray(28)), decipher.final()]);
  }
}
