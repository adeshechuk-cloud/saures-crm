import { lstat, open, rename, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { randomUUID } from 'node:crypto';

export async function syntheticResetDelivery(login: string, token: string) {
  const directory = process.env.SAURES_SYNTHETIC_AUTH_MOCK_DIR;
  if (!directory) return;
  const info = await lstat(directory).catch(() => null);
  // Gate creates a private, disposable directory outside CI evidence.
  if (!/^\/tmp\/saures-auth-mock-[A-Za-z0-9_-]+$/.test(directory) || !info?.isDirectory() ||
      (info.mode & 0o777) !== 0o700 || info.uid !== process.getuid?.()) return;
  const temp = join(directory, '.' + randomUUID());
  try {
    const file = await open(temp, 'wx', 0o600);
    try {
      await file.writeFile(JSON.stringify({token}));
    } finally {
      await file.close();
    }
    await rename(temp, join(directory, login + '.json'));
  } catch {
    // Delivery information is intentionally excluded from the public
    // reset response and runtime logs. The synthetic browser checks the sink.
    await rm(temp, {force: true}).catch(() => {});
  }
}
