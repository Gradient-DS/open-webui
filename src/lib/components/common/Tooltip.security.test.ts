// @vitest-environment jsdom
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import DOMPurify from 'dompurify';
import tippy from 'tippy.js';
import { describe, expect, it } from 'vitest';

const source = readFileSync('src/lib/components/common/Tooltip.svelte', 'utf8');
const formatted = new Function(
	`return ${source.match(/const FORMATTED_CONTENT = (\{[\s\S]*?\n\t\});/)![1]}`
)();

const svelteFiles = (dir: string): string[] =>
	readdirSync(dir, { withFileTypes: true }).flatMap((entry) =>
		entry.isDirectory()
			? svelteFiles(join(dir, entry.name))
			: entry.name.endsWith('.svelte')
				? [join(dir, entry.name)]
				: []
	);

describe('tooltip content', () => {
	it('is shown as written unless a caller asks for formatting', () => {
		expect(source).toContain('export let allowHTML = false;');
		expect(source).toContain(
			'tooltipContent = allowHTML ? DOMPurify.sanitize(content, FORMATTED_CONTENT) : content;'
		);

		const title = '<b>Team</b> <img src="x"> & <form><button>go</button></form>';
		const target = document.body.appendChild(document.createElement('div'));
		const instance = tippy(target, { content: title, allowHTML: false });
		instance.show();
		const box = instance.popper.querySelector('.tippy-content')!;
		expect(box.textContent).toBe(title);
		expect(box.children.length).toBe(0);
		instance.destroy();
	});

	it('keeps text markup but no styles or controls in formatted tooltips', () => {
		const html = DOMPurify.sanitize(
			'<p>One<br><b>two</b></p><pre>x</pre><svg><style>p{color:red}</style></svg>' +
				'<style>p{color:red}</style><form action="/x"><button>go</button><input name="a"></form>' +
				'<span style="position:fixed" class="break-words">three</span>',
			formatted
		);
		const box = document.createElement('div');
		box.innerHTML = String(html);
		expect(box.querySelector('style, svg, form, button, input, [style], [action]')).toBeNull();
		expect(box.querySelector('p b')?.textContent).toBe('two');
		expect(box.querySelector('pre')?.textContent).toBe('x');
		expect(box.querySelector('span.break-words')?.textContent).toBe('three');
	});

	it('is formatted only where the content is built from markup', () => {
		const callers = svelteFiles('src')
			.filter((file) => readFileSync(file, 'utf8').includes('allowHTML={true}'))
			.map((file) => file.replace(/^src\/lib\/components\//, ''))
			.sort();
		expect(callers).toEqual([
			'admin/Settings/Models.svelte',
			'chat/ChatPlaceholder.svelte',
			'chat/MessageInput/Commands/Skills.svelte',
			'chat/MessageInput/Commands/SlashCommands.svelte',
			'chat/Messages/ResponseMessage.svelte',
			'chat/ModelSelector/ModelProfile.svelte',
			'chat/Placeholder.svelte',
			'workspace/Knowledge/KnowledgeBase/SourceControls.svelte',
			'workspace/Models/BuiltinTools.svelte',
			'workspace/Models/Capabilities.svelte',
			'workspace/Models/DataWarnings.svelte',
			'workspace/Models/DefaultFeatures.svelte'
		]);
	});
});
