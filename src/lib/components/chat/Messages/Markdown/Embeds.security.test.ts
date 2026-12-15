import { readFileSync } from 'node:fs';
import { parse } from 'svelte/compiler';
import { describe, expect, it } from 'vitest';

const read = (file: string) => readFileSync(`src/lib/components/${file}.svelte`, 'utf8');

describe('Markdown embed trust propagation', () => {
	it.each(['chat/Messages/Markdown', 'chat/Messages/ContentRenderer', 'chat/Messages/StructuredOutputRenderer', 'chat/Messages/Markdown/MarkdownTokens', 'chat/Messages/Markdown/ConsecutiveDetailsGroup', 'chat/Messages/Markdown/AlertRenderer', 'common/ToolCallDisplay'])('%s defaults to no embeds', (file) => {
		expect(read(file)).toMatch(/export let allowEmbeds\s*=\s*false/);
	});
	it('guards the standalone tool-call sink', () => {
		expect(read('common/ToolCallDisplay')).toContain('{#if allowEmbeds && !grouped && embeds');
	});
	it('passes the trust flag through every nested Markdown and tool renderer', () => {
		for (const file of ['chat/Messages/ContentRenderer', 'chat/Messages/StructuredOutputRenderer', 'chat/Messages/Markdown/MarkdownTokens', 'chat/Messages/Markdown/ColonFenceBlock', 'chat/Messages/Markdown/AlertRenderer']) {
			const source = read(file);
			parse(source);
			const children = source.match(/<(?:Markdown|MarkdownTokens|ToolCallDisplay|ConsecutiveDetailsGroup|ColonFenceBlock|AlertRenderer|svelte:self)\b[\s\S]*?\/>/g) ?? [];
			for (const child of children) expect(child, `${file}: ${child}`).toContain('{allowEmbeds}');
		}
	});
	it('opts in only in editable assistant responses, including the fork final answer', () => {
		const response = read('chat/Messages/ResponseMessage');
		const renderers = response.match(/<ContentRenderer\b[\s\S]*?\/>/g)!;
		expect(renderers).toHaveLength(2);
		for (const child of renderers) expect(child).toContain('allowEmbeds={!readOnly}');
		expect(response).toContain('{#if !readOnly && message?.embeds');
		const channel = read('channel/Messages/Message');
		for (const child of channel.match(/<(?:Markdown|StructuredOutputRenderer)\b[\s\S]*?\/>/g)!) expect(child).toContain('allowEmbeds={false}');
	});
});
