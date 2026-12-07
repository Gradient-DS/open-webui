// [Gradient] Files the sandbox agent delivered stay on the platform as objects of the turn's thread; a message keeps
// only their references. The agent's `sandbox-file` element becomes this reference in `soev/sandbox_files.py`.
import fileSaver from 'file-saver';

import { WEBUI_API_BASE_URL } from '$lib/constants';

const { saveAs } = fileSaver;

export type DeliveredFile = {
	type: 'workspace';
	name: string;
	content_type: string;
	size: number;
	thread_id: string;
	/** The element the agent recorded; a later version names it in `edits`. */
	element_id: string;
	/** The thread object holding the file's bytes. */
	object_id: string;
	/** The thread objects holding its rendered pages (PNG), in order. */
	pages: string[];
	version: number;
	edits?: string | null;
};

const OBJECT_ID = /^[0-9a-f]{32}$/;
const THREAD_ID = /^[A-Za-z0-9_.-]{1,128}$/;

export const isDeliveredFile = (value: unknown): value is DeliveredFile => {
	const file = (value ?? {}) as Record<string, unknown>;
	if (file.type === 'workspace') {
		return (
			typeof file.name === 'string' &&
			typeof file.content_type === 'string' &&
			Number.isInteger(file.size) &&
			(file.size as number) >= 0 &&
			typeof file.thread_id === 'string' &&
			THREAD_ID.test(file.thread_id) &&
			typeof file.element_id === 'string' &&
			file.element_id.length > 0 &&
			typeof file.object_id === 'string' &&
			OBJECT_ID.test(file.object_id) &&
			Array.isArray(file.pages) &&
			file.pages.every((page: unknown) => typeof page === 'string' && OBJECT_ID.test(page)) &&
			Number.isInteger(file.version) &&
			(file.version as number) >= 1
		);
	}
	return false;
};

// Control, format (bidi overrides, zero-width) and line/paragraph separator characters.
const HIDDEN = /[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu;

/** [Gradient] The file's name as shown and saved: without characters that hide or reorder what it says (a right-to-left
 * override can make `report\u202Excod.exe` read as `reportexe.docx`), and without path separators. */
export const deliveredFileName = (file: Pick<DeliveredFile, 'name'>): string =>
	file.name.replace(HIDDEN, '').replace(/[/\\]/g, '_').trim().slice(0, 255) || 'file';

/** [Gradient] One thread object, read as the signed-in user: only the thread's owner can. */
const threadObject = async (threadId: string, objectId: string, name?: string): Promise<Blob> => {
	const query = name ? `?name=${encodeURIComponent(name)}` : '';
	const response = await fetch(
		`${WEBUI_API_BASE_URL}/threads/${encodeURIComponent(threadId)}/objects/${encodeURIComponent(objectId)}${query}`,
		{ headers: { Authorization: `Bearer ${localStorage.token}` }, credentials: 'include' }
	);
	if (!response.ok) throw new Error(`Delivered file download failed: ${response.status}`);
	return response.blob();
};

const fileBlob = (file: DeliveredFile): Promise<Blob> =>
	threadObject(file.thread_id, file.object_id, deliveredFileName(file));

/** Each page as an object URL, loaded with the user's token; the caller revokes them. Throws when one fails. */
export const loadPages = async (file: DeliveredFile): Promise<string[]> => {
	const pages = await Promise.all(file.pages.map((page) => threadObject(file.thread_id, page)));
	return pages.map((page) => URL.createObjectURL(page));
};

/** [Gradient] The largest delivered picture shown in the chat; a larger one stays a card. */
const SHOWN_IMAGE_BYTES = 10 * 1024 * 1024;

/** True for a delivered PNG or JPEG small enough to show in the chat. */
export const isShownImage = (file: DeliveredFile): boolean =>
	['image/png', 'image/jpeg', 'image/gif', 'image/webp', 'image/svg+xml'].includes(
		file.content_type
	) && file.size <= SHOWN_IMAGE_BYTES;

/** The delivered picture as a data URL, loaded with the user's token. Throws when it cannot be read. */
export const loadImage = async (file: DeliveredFile): Promise<string> => {
	const data = await fileBlob(file);
	return await new Promise((resolve, reject) => {
		const reader = new FileReader();
		reader.onload = () => resolve(reader.result as string);
		reader.onerror = () => reject(reader.error);
		reader.readAsDataURL(new Blob([data], { type: file.content_type }));
	});
};

/** A loaded picture as PNG for the clipboard, drawn on a canvas unless it is one already;
 * an animation gives its first frame, an SVG is drawn at its own size. */
export const pngBlob = async (dataUrl: string): Promise<Blob> => {
	if (dataUrl.startsWith('data:image/png')) return await (await fetch(dataUrl)).blob();
	const image = new Image();
	image.src = dataUrl;
	await image.decode();
	const canvas = document.createElement('canvas');
	canvas.width = image.naturalWidth || 800;
	canvas.height = image.naturalHeight || 600;
	canvas.getContext('2d')?.drawImage(image, 0, 0, canvas.width, canvas.height);
	return await new Promise((resolve, reject) =>
		canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error('no PNG'))), 'image/png')
	);
};

/** [Gradient] The largest delivered text file the panel shows. */
const SHOWN_TEXT_BYTES = 5 * 1024 * 1024;
const TEXT_TYPES = ['text/csv', 'text/plain', 'text/markdown', 'application/json'];

/** True for a delivered CSV, text, markdown or JSON file small enough to preview. */
export const isTextPreview = (file: DeliveredFile): boolean =>
	TEXT_TYPES.includes(file.content_type) && file.size <= SHOWN_TEXT_BYTES;

/** [Gradient] The largest delivered HTML page the panel runs; plotly's own script is about 5 MB of it. */
const SHOWN_HTML_BYTES = 25 * 1024 * 1024;

/** True for a delivered HTML page small enough to show in the panel. */
export const isHtmlPage = (file: DeliveredFile): boolean =>
	file.content_type === 'text/html' && file.size <= SHOWN_HTML_BYTES;

/** The delivered file as text. Throws when it cannot be read. */
export const loadText = async (file: DeliveredFile): Promise<string> =>
	await (await fileBlob(file)).text();

/** Throws when the file cannot be read. */
export const downloadDeliveredFile = async (file: DeliveredFile): Promise<void> => {
	const data = await fileBlob(file);
	saveAs(data, deliveredFileName(file));
};

/** The file's type as its extension, e.g. PPTX. */
export const fileKind = (file: DeliveredFile): string =>
	(deliveredFileName(file).split('.').pop() ?? '').toUpperCase();

export const newestFileVersionIndex = (
	contents: Array<{ file?: DeliveredFile }>,
	requested: DeliveredFile
): number => {
	const files = new Map(
		contents.flatMap(({ file }) => (file ? [[file.element_id, file] as const] : []))
	);
	files.set(requested.element_id, requested);
	const root = (file: DeliveredFile): string | null => {
		let id = file.element_id;
		const visited = new Set<string>();
		while (!visited.has(id)) {
			visited.add(id);
			const parent = files.get(id)?.edits;
			if (!parent) return id;
			id = parent;
		}
		return null;
	};
	const requestedRoot = root(requested);
	if (requestedRoot === null) return -1;
	let selected = -1;
	let version = 0;
	contents.forEach(({ file }, index) => {
		if (file && root(file) === requestedRoot && file.version >= version) {
			selected = index;
			version = file.version;
		}
	});
	return selected;
};
