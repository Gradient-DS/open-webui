// @vitest-environment jsdom
import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import ts from 'typescript';
import JSZip from 'jszip';
import { renderAsync } from 'docx-preview';

const source = readFileSync('src/lib/components/common/DocxPreview.svelte', 'utf8');
const options = new Function(`return ${source.match(/containerEl, styleEl, (\{[\s\S]*?\})\);/)![1]}`)();

describe('DOCX preview security', () => {
	it('omits a document-supplied HTML subdocument with the preview options', async () => {
		const zip = new JSZip();
		zip.file('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/word/evil.html" ContentType="text/html"/></Types>');
		zip.file('_rels/.rels', '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>');
		zip.file('word/document.xml', '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><w:body><w:altChunk r:id="html"/><w:p><w:r><w:t>Document text</w:t></w:r></w:p></w:body></w:document>');
		zip.file('word/_rels/document.xml.rels', '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="html" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/aFChunk" Target="evil.html"/></Relationships>');
		zip.file('word/evil.html', '<script>localStorage.token</script>');
		const container = document.createElement('div');
		await renderAsync(await zip.generateAsync({ type: 'arraybuffer' }), container, document.createElement('div'), options);
		expect(container.textContent).toContain('Document text');
		expect(container.querySelector('iframe')).toBeNull();
	});

	it('removes unsafe targets while retaining ordinary links and bookmarks', () => {
		const container = document.createElement('div');
		const targets = ['javascript:alert(1)', 'JaVa\nscript:alert(1)', 'data:text/html,x', 'file:///secret', '', 'https://example.org', 'mailto:a@example.org', 'tel:123', '#bookmark', '/file'];
		for (const target of targets) {
			const link = document.createElement('a');
			link.setAttribute('href', target);
			container.append(link);
		}
		const schemes = source.match(/const SAFE_LINK_SCHEMES = [^;]+;/)?.[0] ?? '';
		const guards = source.match(/\tconst isSafeLinkTarget[\s\S]*?(?=\n\tconst renderDocx)/)?.[0] ?? '';
		const js = ts.transpile(`${schemes}\n${guards}\nstripUnsafeLinkTargets();`);
		new Function('containerEl', 'document', js)(container, document);
		expect([...container.children].map((link) => link.getAttribute('href'))).toEqual([
			null, null, null, null, null, ...targets.slice(5)
		]);
	});
});
