// [Claude] GRA-892: the agent asks before a tool call that changes data; the message shows a yes/no card.

/** The card the backend puts on an assistant message (`soev/tool_questions.py`). */
export type ToolQuestion = {
	/** The question's id, `stream:seq`: what the answer names. */
	id: string;
	/** The call exactly as it runs after a yes. */
	call: { id: string; name: string; arguments: Record<string, unknown> };
	/** The chosen server's id and short name; null when the called name matches none of the turn's servers. */
	source: string | null;
	server: string | null;
	/** The server's own name for the tool, else the called name. */
	tool: string;
	description: string;
};

/** What the card's answer came to: sent, or refused with a reason and whether the question ended. */
export type AnswerOutcome = { ok: true } | { ok: false; message: string; ended: boolean };

export type AnswerToolQuestion = (
	messageId: string,
	question: ToolQuestion,
	approve: boolean
) => Promise<AnswerOutcome>;

/** The context key under which the chat offers its answer function to the cards of its messages. */
export const TOOL_QUESTION = 'tool-question';

type HistoryLike = {
	currentId: string | null;
	messages: Record<
		string,
		{ id: string; parentId: string | null; role?: string; question?: unknown }
	>;
};

export const isToolQuestion = (value: unknown): value is ToolQuestion => {
	const question = value as ToolQuestion | null;
	return (
		!!question &&
		typeof question === 'object' &&
		typeof question.id === 'string' &&
		!!question.call &&
		typeof question.call.name === 'string'
	);
};

/**
 * The question waiting on the shown branch of the chat, if any: while it waits, only its answer is accepted
 * (decision 68), so a new message is held back.
 */
export const waitingQuestion = (
	history: HistoryLike | null | undefined
): { messageId: string; question: ToolQuestion } | null => {
	let id = history?.currentId ?? null;
	const seen = new Set<string>();
	while (id && history?.messages[id] && !seen.has(id)) {
		seen.add(id);
		const message = history.messages[id];
		if (message.role === 'assistant' && isToolQuestion(message.question)) {
			return { messageId: id, question: message.question };
		}
		id = message.parentId;
	}
	return null;
};

/** One value of the call as the card shows it: text as written, anything else as compact JSON. */
export const shownValue = (value: unknown): string => {
	if (typeof value === 'string') return value;
	try {
		return JSON.stringify(value);
	} catch {
		return String(value);
	}
};
