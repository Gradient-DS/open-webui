import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

const source = readFileSync(
	'src/lib/components/chat/MessageInput/InputVariablesModal.svelte',
	'utf8'
);
const allowed: Set<string> = new Function(
	`return ${source.match(/const ALLOWED_INPUT_ATTRIBUTES = (new Set\(\[[\s\S]*?\]\));/)![1]}`
)();
const filter = source.match(
	/\{@const variableAttributes = (Object\.fromEntries\([\s\S]*?\n\t*\))\}/
)![1];
const attributesFor = (definition: Record<string, unknown>) =>
	new Function('variables', 'variable', 'ALLOWED_INPUT_ATTRIBUTES', `return ${filter}`)(
		{ x: definition },
		'x',
		allowed
	);

describe('prompt input variable attributes', () => {
	it('never lets a prompt set an event handler or another active attribute', () => {
		for (const name of allowed) {
			expect(name).toMatch(/^[a-z-]+$/);
			expect(name.startsWith('on')).toBe(false);
		}
		for (const name of ['style', 'class', 'id', 'type', 'value', 'src', 'href', 'formaction']) {
			expect(allowed.has(name)).toBe(false);
		}
		expect(
			attributesFor({
				type: 'text',
				placeholder: 'Name',
				required: true,
				onfocus: 'x',
				ONFOCUS: 'x',
				OnClick: 'x',
				style: 'x',
				formaction: 'x'
			})
		).toEqual({ placeholder: 'Name', required: true });
	});

	it('spreads only the filtered attributes onto inputs', () => {
		const spreads = [...source.matchAll(/\{\.\.\.([^}]+)\}/g)].map((match) => match[1]);
		expect(spreads.length).toBeGreaterThan(0);
		expect(new Set(spreads)).toEqual(new Set(['variableAttributes']));
	});
});
