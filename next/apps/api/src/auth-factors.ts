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

function seal(key: Buffer, aad: string, plaintext: Buffer) {
  const nonce = randomBytes(12);
  const cipher = createCipheriv('aes-256-gcm', key, nonce);
  cipher.setAAD(Buffer.from(aad));
  const ciphertext = Buffer.concat([cipher.update(plaintext), cipher.final()]);
  return Buffer.concat([nonce, cipher.getAuthTag(), ciphertext]).toString('base64url');
}

function open(key: Buffer, aad: string, packet: string) {
  const bytes = Buffer.from(packet, 'base64url');
  const decipher = createDecipheriv('aes-256-gcm', key, bytes.subarray(0, 12));
  decipher.setAAD(Buffer.from(aad));
  decipher.setAuthTag(bytes.subarray(12, 28));
  return Buffer.concat([decipher.update(bytes.subarray(28)), decipher.final()]);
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
    const dek = randomBytes(32);
    const body = seal(dek, `saures-pilot-totp:factor:${userId}`, secret);
    return this.wrapKey(userId, dek, body);
  }

  decrypt(userId: bigint, value: EncryptedFactor) {
    const key = this.keys.get(value.key_version);
    if (!key) throw Error('Synthetic Auth factor key unavailable');
    if (!value.encrypted_factor.startsWith('v2.')) {
      return open(key, `saures-pilot-totp:${userId}:${value.key_version}`, value.encrypted_factor);
    }
    const {dek, body} = this.unwrapKey(userId, key, value);
    return open(dek, `saures-pilot-totp:factor:${userId}`, body);
  }

  rewrap(userId: bigint, value: EncryptedFactor): EncryptedFactor {
    if (!value.encrypted_factor.startsWith('v2.')) return this.encrypt(userId, this.decrypt(userId, value));
    if (value.key_version === this.current) return value;
    const key = this.keys.get(value.key_version);
    if (!key) throw Error('Synthetic Auth factor key unavailable');
    const {dek, body} = this.unwrapKey(userId, key, value);
    return this.wrapKey(userId, dek, body);
  }

  private wrapKey(userId: bigint, dek: Buffer, body: string): EncryptedFactor {
    const wrapped = seal(this.keys.get(this.current)!, `saures-pilot-totp:dek:${userId}:${this.current}`, dek);
    return {key_version: this.current, encrypted_factor: `v2.${wrapped}.${body}`};
  }

  private unwrapKey(userId: bigint, key: Buffer, value: EncryptedFactor) {
    const [, wrapped, body, extra] = value.encrypted_factor.split('.');
    if (!wrapped || !body || extra !== undefined) throw Error('Invalid synthetic Auth envelope');
    const dek = open(key, `saures-pilot-totp:dek:${userId}:${value.key_version}`, wrapped);
    return {dek, body};
  }
}
