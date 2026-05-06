import { createHash } from 'crypto';

export const hashPassword = (plaintext: string): string =>
  createHash('sha256').update(plaintext, 'utf8').digest('base64');
