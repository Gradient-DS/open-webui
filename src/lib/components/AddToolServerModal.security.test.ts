import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

const source = readFileSync('src/lib/components/AddToolServerModal.svelte', 'utf8');
const credential = source.match(/await getToolServerData\(\s*([^\n]+),\n/)![1];
const sent = (auth_type: string) =>
	new Function('auth_type', 'key', 'localStorage', `return ${credential}`)(auth_type, 'typed-key', {
		token: 'session-token'
	});

describe('direct tool server connection check', () => {
	it('sends the session token only when session authentication is chosen', () => {
		expect(sent('bearer')).toBe('typed-key');
		expect(sent('session')).toBe('session-token');
		for (const auth_type of ['none', 'system_oauth', 'oauth_2.1', '']) {
			expect(sent(auth_type)).toBeNull();
		}
	});
});
