// [Claude] GRA-892: answer the question the agent asks before a tool call that changes data.
import { EventSourceParserStream } from 'eventsource-parser/stream';
import { WEBUI_API_BASE_URL } from '$lib/constants';

export type AnswerBody = { answering: string; approve: boolean };

/** Why an answer was not sent; `ended` means the question is gone (the card goes), else it can be answered again. */
export class AnswerRefused extends Error {
	constructor(
		message: string,
		readonly code: string,
		readonly ended: boolean
	) {
		super(message);
	}
}

/**
 * Send a yes or no. A saved chat streams the turn on through the chat's socket and returns its task ids; a platform
 * thread or a temporary chat streams it in the response, passed chunk by chunk to `chunk`.
 */
export const answerQuestion = async (
	token: string,
	chatId: string,
	messageId: string,
	body: AnswerBody,
	{
		language,
		accepted,
		chunk,
		signal
	}: {
		language: string;
		/** soev-api took the answer and its turn streams in this response. */
		accepted?: () => void;
		chunk: (data: Record<string, unknown>) => Promise<void>;
		signal?: AbortSignal;
	}
): Promise<{ task_ids: string[] }> => {
	const response = await fetch(
		`${WEBUI_API_BASE_URL}/chats/${encodeURIComponent(chatId)}/messages/${encodeURIComponent(messageId)}/answer`,
		{
			method: 'POST',
			headers: {
				Accept: 'application/json',
				'Accept-Language': language,
				'Content-Type': 'application/json',
				authorization: `Bearer ${token}`
			},
			body: JSON.stringify({ answering: body.answering, approve: body.approve }),
			signal
		}
	);
	if (!response.headers.get('Content-Type')?.includes('text/event-stream')) {
		const result = await response.json().catch(() => ({}));
		if (!response.ok || result?.error) throw refusal(result);
		return { task_ids: Array.isArray(result?.task_ids) ? result.task_ids : [] };
	}
	if (!response.body)
		throw new AnswerRefused('Server connection failed', 'service_unavailable', false);
	accepted?.();
	const reader = response.body
		.pipeThrough(new TextDecoderStream())
		.pipeThrough(new EventSourceParserStream())
		.getReader();
	try {
		while (!signal?.aborted) {
			const { value, done } = await reader.read();
			if (done || value.data.trim() === '[DONE]') break;
			await chunk(JSON.parse(value.data));
		}
	} finally {
		await reader.cancel();
		reader.releaseLock();
	}
	await chunk({ done: true });
	return { task_ids: [] };
};

const refusal = (result: Record<string, any>): AnswerRefused => {
	const error = result?.error ?? {};
	const message =
		typeof error.message === 'string'
			? error.message
			: typeof result?.detail === 'string'
				? result.detail
				: 'Your answer could not be sent. Try again.';
	return new AnswerRefused(message, String(error.code ?? 'failed'), error.question === 'ended');
};
