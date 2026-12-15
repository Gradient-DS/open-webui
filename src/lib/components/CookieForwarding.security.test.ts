import { readFileSync } from 'node:fs';
import { parse } from 'svelte/compiler';
import { describe, expect, it } from 'vitest';

describe('explicit cookie forwarding', () => {
	it.each(['AddConnectionModal', 'AddToolServerModal', 'AddTerminalServerModal'])('%s defaults off and persists the setting', (name) => {
		const source = readFileSync(`src/lib/components/${name}.svelte`, 'utf8');
		parse(source);
		expect(source).toContain('let forwardCookies = false');
		expect(source).toContain('forward_cookies: forwardCookies');
		expect(source).toContain('bind:state={forwardCookies}');
	});
	it('includes the Dutch labels', () => {
		const nl = JSON.parse(readFileSync('src/lib/i18n/locales/nl-NL/translation.json', 'utf8'));
		expect(nl['Forward cookies']).toBeTruthy();
		expect(nl['Forward cookies from your Open WebUI request to this server.']).toBeTruthy();
	});
});
