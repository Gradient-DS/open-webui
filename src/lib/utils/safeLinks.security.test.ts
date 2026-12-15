import { readFileSync } from 'node:fs';
import ts from 'typescript';
import { describe, expect, it } from 'vitest';

const source = readFileSync('src/lib/utils/index.ts', 'utf8');
// Exercise the exact URL resolver used by the Svelte anchors without importing unrelated workers.
const body = source.match(/const SAFE_LINK_PROTOCOLS[\s\S]*?(?=\nexport const isYoutubeUrl)/)?.[0] ?? '';
const safeLinkUrl = new Function(ts.transpile(body.replace('export ', '')) + '\nreturn typeof safeLinkUrl === "function" ? safeLinkUrl : (url) => url;')();

describe('rendered link schemes', () => {
	it.each(['javascript:alert(1)', 'JaVa\nscript:alert(1)', 'data:text/html,x', 'file:///secret', 'vbscript:x'])('removes %s', (url) => {
		expect(safeLinkUrl(url)).toBeUndefined();
	});
	it.each(['https://example.org', 'HTTP://example.org', '/notes/1', '#section', '//example.org', 'mailto:a@b.org', 'tel:123'])('keeps %s', (url) => {
		expect(safeLinkUrl(url)).toBe(url);
	});
	it('guards both markdown anchor branches and web search results', () => {
		const markdown = readFileSync('src/lib/components/chat/Messages/Markdown/MarkdownInlineTokens.svelte', 'utf8');
		expect(markdown.match(/href=\{safeHref\}/g)).toHaveLength(2);
		expect(markdown).toContain('safeLinkUrl(token.href)');
		const search = readFileSync('src/lib/components/chat/Messages/ResponseMessage/WebSearchResults.svelte', 'utf8');
		expect(search).toContain('href={safeLinkUrl(item.link)}');
		expect(search).toContain('href={safeLinkUrl(url)}');
	});
	it('uses HTTP validation for custom citation links', () => {
		const helper = readFileSync('src/lib/components/chat/Messages/Citations/useCitationDocument.ts', 'utf8');
		expect(helper).not.toContain("includes('http')");
		expect(helper).toContain('isValidHttpUrl(sourceUrl)');
	});
});
