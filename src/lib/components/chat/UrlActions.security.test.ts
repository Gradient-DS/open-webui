import { readFileSync } from 'node:fs';
import ts from 'typescript';
import { parse } from 'svelte/compiler';
import { describe, expect, it, vi } from 'vitest';

const source = readFileSync('src/lib/components/chat/Chat.svelte', 'utf8');
const AsyncFunction = Object.getPrototypeOf(async () => {}).constructor;

describe('URL-supplied actions', () => {
	it('prefills a query without submitting it, even with submit=true', async () => {
		const start = source.indexOf("} else if ($page.url.searchParams.get('q'))");
		const end = source.indexOf('\n\t\tselectedModels = selectedModels.map', start);
		const branch = source.slice(start, end).replace('} else if', 'if');
		const setText = vi.fn(), submit = vi.fn();
		await new AsyncFunction('$page', 'messageInput', 'submitHandler', 'tick', branch)(
			{ url: new URL('https://webui.example/?q=attacker&submit=true') }, { setText }, submit, async () => {}
		);
		expect(setText).toHaveBeenCalledWith('attacker');
		expect(submit).not.toHaveBeenCalled();
	});
	it('defers content loading and voice calls to confirmation', () => {
		const start = source.indexOf("const youtube = $page.url.searchParams.get('youtube')");
		expect(start).toBeGreaterThan(0);
		const setup = source.slice(start, source.indexOf("if ($page.url.searchParams.get('web-search')", start));
		expect(setup).not.toContain('uploadWeb(');
		expect(setup).not.toContain('openCallOverlay(');
		expect(source).toContain('show={pendingUrlActions !== null}');
		expect(source).toContain('on:cancel={() => (pendingUrlActions = null)}');
		expect(source).toContain('beforeNavigate(() => {\n\t\tpendingUrlActions = null;');
	});
	it('stops confirmed actions when navigation changes during a fetch', async () => {
		const dialog = source.match(/<EventConfirmDialog\n\tshow=\{pendingUrlActions[\s\S]*?<\/EventConfirmDialog>/)?.[0];
		expect(dialog).toBeTruthy();
		const callback = dialog!.match(/on:confirm=\{(async \(\) => \{[\s\S]*?\n\t\})\}/)![1];
		const page = { url: new URL('https://webui.example/') };
		const upload = vi.fn().mockImplementation(async () => { page.url = new URL('https://webui.example/other'); });
		const call = vi.fn();
		await new Function('$page', 'uploadWeb', 'openCallOverlay', ts.transpile(`let pendingUrlActions = { urls: ['first', 'second'], call: true }; return (${callback})();`))(page, upload, call);
		expect(upload).toHaveBeenCalledExactlyOnceWith('first');
		expect(call).not.toHaveBeenCalled();
	});
	it.each(['src/routes/(app)/notes/+page.svelte', 'src/routes/(app)/notes/new/+page.svelte'])('%s creates notes only after confirmation', (path) => {
		const note = readFileSync(path, 'utf8');
		parse(note);
		const mount = note.match(/onMount\([\s\S]*?\n\t\}\);/)?.[0] ?? '';
		expect(mount).not.toContain('createNoteHandler(');
		expect(note).toContain('<ConfirmDialog');
		expect(note).toContain('on:confirm=');
	});
});
