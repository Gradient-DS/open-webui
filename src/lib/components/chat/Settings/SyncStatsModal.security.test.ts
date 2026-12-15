import { readFileSync } from 'node:fs';
import ts from 'typescript';
import { describe, expect, it, vi } from 'vitest';

const source = readFileSync('src/lib/components/chat/Settings/SyncStatsModal.svelte', 'utf8');
const handler = source.match(/const handleMessage[\s\S]*?\n\t};/)![0];
const origins = ['https://openwebui.com', 'https://www.openwebui.com', 'http://localhost:9999'];
const handle = new Function('COMMUNITY_ORIGINS', 'exportSingleChatStats', 'localStorage', 'window', ts.transpile(handler) + '\nreturn handleMessage;');

describe('community stats messages', () => {
	it('ignores untrusted origins without an authenticated fetch or reply', async () => {
		const fetch = vi.fn().mockResolvedValue({ token: 'secret' });
		const reply = vi.fn();
		await handle(origins, fetch, { token: 'secret' }, { opener: { postMessage: reply } })({ origin: 'https://attacker.example', data: { type: 'verify:chat', id: '../../../auths/' } });
		expect(fetch).not.toHaveBeenCalled();
		expect(reply).not.toHaveBeenCalled();
	});
	it.each(origins)('replies only to the validated origin %s', async (origin) => {
		const reply = vi.fn();
		await handle(origins, vi.fn().mockResolvedValue({ stats: [] }), { token: 'secret' }, { opener: { postMessage: reply } })({ origin, data: { type: 'verify:chat', id: 'chat' } });
		expect(reply).toHaveBeenCalledWith(expect.anything(), origin);
	});
	it('encodes the chat id into one authenticated URL segment', async () => {
		const api = readFileSync('src/lib/apis/chats/index.ts', 'utf8');
		const fn = api.match(/export const exportSingleChatStats[\s\S]*?\n};/)![0].replace('export ', '');
		const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) });
		await new Function('fetch', 'WEBUI_API_BASE_URL', ts.transpile(fn) + '\nreturn exportSingleChatStats("secret", "../../../auths/");')(fetch, '/api/v1');
		expect(fetch.mock.calls[0][0]).toBe('/api/v1/chats/stats/export/..%2F..%2F..%2Fauths%2F');
		expect(source).not.toMatch(/postMessage\([^;]*['"]\*['"]/);
	});
});
