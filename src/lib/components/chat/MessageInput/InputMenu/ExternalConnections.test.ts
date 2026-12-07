import { expect, it } from 'vitest';
import { render } from 'svelte/server';
import { writable } from 'svelte/store';
import { createInstance } from 'i18next';
import en from '$lib/i18n/locales/en-US/translation.json';
import nl from '$lib/i18n/locales/nl-NL/translation.json';
import type { ToolSource } from '$lib/apis/toolSources';
import ExternalConnections from './ExternalConnections.svelte';

const source = (id: string, name: string, extra: Partial<ToolSource> = {}): ToolSource => ({
	id: `00000000-0000-4000-8000-0000000000${id}`,
	kind: 'mcp',
	name,
	group_name: 'Fictional group',
	countries: ['NL'],
	...extra
});
const api = source('01', 'Fictional Weather', { kind: 'openapi' });
const shared = source('02', 'Fictional Shared');
const connected = source('03', 'Fictional Atlas', { sign_in: 'connected' });
const required = source('04', 'Fictional Ledger', { sign_in: 'required' });

const show = async (selected: string[], language = 'en-US', signingIn: string | null = null) => {
	const i18n = createInstance();
	await i18n.init({
		lng: language,
		returnEmptyString: false,
		keySeparator: false,
		nsSeparator: false,
		resources: { 'en-US': { translation: en }, 'nl-NL': { translation: nl } }
	});
	return render(ExternalConnections, {
		props: {
			sources: [api, shared, connected, required],
			selectedToolSourceIds: selected,
			signingIn
		},
		context: new Map([['i18n', writable(i18n)]])
	}).body;
};

it.each([
	['en-US', 'Connect to Fictional Ledger', '>Connect<'],
	['nl-NL', 'Verbinden met Fictional Ledger', '>Verbinden<']
])(
	'offers Connect only beside a personal server that needs a sign-in (%s)',
	async (language, label, action) => {
		const body = await show([], language);
		expect(body).toContain(`aria-label="${label}"`);
		expect(body.split(action)).toHaveLength(2);
		for (const other of [api, shared, connected])
			expect(body).not.toContain(`aria-label="${label.replace('Fictional Ledger', other.name)}"`);
		// Picking it signs in instead of selecting it: its row is not a selection toggle.
		expect(body.match(/aria-pressed="false"/g)).toHaveLength(3);
	}
);

it('keeps a selected server that needs a sign-in removable apart from its Connect', async () => {
	const body = await show([required.id]);
	expect(body).toContain('aria-label="Connect to Fictional Ledger"');
	expect(body).toContain('aria-label="Deselect Fictional Ledger"');
	expect(body.match(/aria-pressed="true"/g)).toHaveLength(1);
});

it('shows the sign-in in progress and holds every other sign-in', async () => {
	const body = await show([], 'en-US', required.id);
	expect(body).not.toContain('>Connect<');
	expect(body).toMatch(
		/aria-label="Connect to Fictional Ledger"[^>]*disabled|disabled[^>]*aria-label="Connect to Fictional Ledger"/
	);
});
