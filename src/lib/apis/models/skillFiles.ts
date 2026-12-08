// [Gradient] An assistant's skill folder: the owner writes, whoever may use the assistant reads.
import { WEBUI_API_BASE_URL } from '$lib/constants';

export type AssistantSkillFile = { path: string; size: number };
// 'processing': accepted and still being stored; the folder lists it once stored.
export type StoredAssistantSkillFile = AssistantSkillFile & { status: 'stored' | 'processing' };

const request = async (token: string, id: string, suffix: string, init: RequestInit = {}) => {
	const response = await fetch(
		`${WEBUI_API_BASE_URL}/models/id/${encodeURIComponent(id)}/${suffix}`,
		{
			...init,
			headers: {
				Authorization: `Bearer ${token}`,
				'Accept-Language': document.documentElement.lang,
				...init.headers
			}
		}
	);
	if (!response.ok) throw new Error((await response.json()).detail);
	return response;
};

export const getAssistantSkillFiles = async (
	token: string,
	id: string
): Promise<AssistantSkillFile[]> => (await request(token, id, 'skill-files')).json();

export const putAssistantSkillFile = async (
	token: string,
	id: string,
	path: string,
	blob: Blob
): Promise<StoredAssistantSkillFile> => {
	const body = new FormData();
	body.append('path', path);
	body.append('file', blob, path.split('/').pop());
	return (await request(token, id, 'skill-files', { method: 'PUT', body })).json();
};

export const deleteAssistantSkillFile = async (token: string, id: string, path: string) =>
	(
		await request(token, id, `skill-files?${new URLSearchParams({ path })}`, { method: 'DELETE' })
	).json();

export const exportAssistantSkill = async (token: string, id: string): Promise<Blob> =>
	(await request(token, id, 'skill')).blob();
