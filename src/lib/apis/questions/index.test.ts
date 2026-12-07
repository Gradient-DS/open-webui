import { afterEach, expect, it, vi } from 'vitest';
import { AnswerRefused, answerQuestion } from './index';

const json = (body: unknown, status = 200) =>
	new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
afterEach(() => vi.unstubAllGlobals());

it('sends only the question id and the yes or no, in the chosen language', async () => {
	const fetch = vi.fn().mockResolvedValue(json({ status: true, task_ids: ['task-1'] }));
	vi.stubGlobal('fetch', fetch);
	const chunk = vi.fn();
	const result = await answerQuestion(
		'token',
		'chat-1',
		'thread:gen:3',
		{ answering: 'root:4', approve: false },
		{ language: 'nl-NL', chunk }
	);
	expect(result).toEqual({ task_ids: ['task-1'] });
	const [url, init] = fetch.mock.calls[0];
	expect(url).toBe('/api/v1/chats/chat-1/messages/thread%3Agen%3A3/answer');
	expect(JSON.parse(init.body)).toEqual({ answering: 'root:4', approve: false });
	expect(init.headers['Accept-Language']).toBe('nl-NL');
	expect(chunk).not.toHaveBeenCalled();
});

it('streams a platform thread answer into the message after it was taken', async () => {
	const stream = new Response(
		'data: {"choices":[{"delta":{"content":"Added it."}}]}\n\ndata: [DONE]\n\n',
		{ headers: { 'Content-Type': 'text/event-stream' } }
	);
	vi.stubGlobal('fetch', vi.fn().mockResolvedValue(stream));
	const order: string[] = [];
	const accepted = vi.fn(() => order.push('accepted'));
	const chunk = vi.fn(async (data: Record<string, unknown>) => {
		order.push(JSON.stringify(data));
	});
	await answerQuestion(
		'token',
		'thread',
		'm',
		{ answering: 'root:4', approve: true },
		{ language: 'en-US', accepted, chunk }
	);
	expect(order).toEqual([
		'accepted',
		'{"choices":[{"delta":{"content":"Added it."}}]}',
		'{"done":true}'
	]);
});

it('says why an answer was not sent and whether the question ended', async () => {
	vi.stubGlobal(
		'fetch',
		vi
			.fn()
			.mockResolvedValueOnce(
				json(
					{ error: { code: 'question_closed', message: 'No longer open.', question: 'ended' } },
					409
				)
			)
			.mockResolvedValueOnce(
				json({ error: { code: 'invalid_field', message: 'Sign in.', question: 'open' } }, 422)
			)
	);
	const send = () =>
		answerQuestion(
			'token',
			'chat',
			'm',
			{ answering: 'root:4', approve: true },
			{ language: 'en-US', chunk: vi.fn() }
		);
	const ended = await send().catch((error) => error);
	expect(ended).toBeInstanceOf(AnswerRefused);
	expect([ended.message, ended.code, ended.ended]).toEqual([
		'No longer open.',
		'question_closed',
		true
	]);
	const open = await send().catch((error) => error);
	expect([open.message, open.ended]).toEqual(['Sign in.', false]);
});
