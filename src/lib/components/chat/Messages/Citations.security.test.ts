import { readFileSync } from 'node:fs';
import ts from 'typescript';
import { describe, expect, it } from 'vitest';

const source = readFileSync('src/lib/components/chat/Messages/Citations.svelte', 'utf8');
const handler = source.match(/export const showSourceModal[\s\S]*?\n\t};/)![0].replace('export ', '');
const utils = readFileSync('src/lib/utils/index.ts', 'utf8');
const http = utils.match(/export const isValidHttpUrl[\s\S]*?\n};/)![0].replace('export ', '');

const openCitation = (url: unknown, readOnly: boolean) => {
	const citation = { source: { embed_url: url } };
	const opened: unknown[] = [];
	const set = (value: unknown) => opened.push(value);
	const run = new Function('citationAt', 'window', 'embed', 'showControls', 'showEmbeds', 'readOnly', ts.transpile(`
		let selectedCitation, showCitationModal = false;
		const citations = [], sourceId = 1, chatId = 'chat', id = 'message';
		${http}
		${handler}
		showSourceModal(sourceId);
		return showCitationModal;
	`));
	return { modal: run(() => citation, { open: set }, { set }, { set }, { set }, readOnly), opened };
};

describe('citation embed navigation', () => {
	it.each([true, false])('rejects script and HTML embeds, readOnly=%s', (readOnly) => {
		for (const url of ['javascript:alert(1)', 'data:text/html,x', '<script>x</script>', 123]) {
			expect(openCitation(url, readOnly)).toEqual({ modal: true, opened: [] });
		}
	});
	it.each(['https://example.org', 'http://example.org', '//example.org/file'])('allows %s', (url) => {
		expect(openCitation(url, true)).toEqual({ modal: false, opened: [url] });
		expect(openCitation(url, false).opened).toContainEqual(expect.objectContaining({ url }));
	});
});
