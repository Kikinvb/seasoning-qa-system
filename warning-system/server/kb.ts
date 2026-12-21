import { createHmac } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { z } from 'zod';
import { kbReferenceSchema, type KbReference } from './model.js';

const kbResponseSchema = z.object({
  items: z.array(kbReferenceSchema).max(5).default([]),
});

function readIntegrationSecret(): string | null {
  const inline = process.env.WARNING_INTEGRATION_SECRET?.trim();
  if (inline && inline.length >= 32) return inline;
  const file = process.env.WARNING_SECRET_FILE || '/run/secrets/warning_integration';
  try {
    const secret = readFileSync(file, 'utf8').trim();
    return secret.length >= 32 ? secret : null;
  } catch {
    return null;
  }
}

export async function fetchKbReferences(
  title: string,
  body: string,
  fetcher: typeof fetch = fetch,
): Promise<KbReference[]> {
  const endpoint = process.env.KB_INTERNAL_URL?.trim();
  if (!endpoint) return [];
  const secret = readIntegrationSecret();
  if (!secret) return [];
  try {
    const timestamp = String(Math.floor(Date.now() / 1000));
    const payload = JSON.stringify({
      title: (title || '').slice(0, 300),
      body: (body || '').slice(0, 3000),
      limit: 3,
    });
    const signature = createHmac('sha256', secret)
      .update(`${timestamp}.${payload}`)
      .digest('hex');
    const response = await fetcher(endpoint, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Warning-Timestamp': timestamp,
        'X-Warning-Signature': signature,
      },
      body: payload,
      signal: AbortSignal.timeout(10000),
    });
    if (!response.ok) return [];
    const parsed = kbResponseSchema.safeParse(await response.json());
    return parsed.success ? parsed.data.items : [];
  } catch {
    return [];
  }
}
