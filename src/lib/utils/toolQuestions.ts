// [Claude] GRA-892: the agent asks before a tool call that changes data; the message shows a yes/no card.

/** One call as a card names it. */
export type AskedCall = {
	/** The call exactly as it runs after a yes. */
	call: { id: string; name: string; arguments: Record<string, unknown> };
	/** The chosen server's id and short name; null when the called name matches none of the turn's servers. */
	source: string | null;
	server: string | null;
	/** The server's own name for the tool, else the called name. */
	tool: string;
	description: string;
};

/** The card the backend puts on an assistant message (`soev/tool_questions.py`). */
export type ToolQuestion = AskedCall & {
	/** The question's id, `stream:seq`: what the answer names. */
	id: string;
	/** The calls the agent asks about next, each with its own question: one yes on the card can cover them. */
	also?: AskedCall[];
};

/** What the card's answer came to: sent, or refused with a reason and whether the question ended. */
export type AnswerOutcome = { ok: true } | { ok: false; message: string; ended: boolean };

/** `all` with a yes also answers yes to the questions about the calls the card lists in `also`, as they come. */
export type AnswerToolQuestion = (
	messageId: string,
	question: ToolQuestion,
	approve: boolean,
	all?: boolean
) => Promise<AnswerOutcome>;

/**
 * What a yes given ahead covers: this call with exactly these values. A later question about the same call id with
 * other values is not covered, and is asked as usual.
 */
export const callKey = (call: AskedCall['call']): string =>
	JSON.stringify([call.id, call.name, call.arguments ?? {}]);

/** The calls a yes to all on this card covers besides its own. */
export const coveredAhead = (question: ToolQuestion): Set<string> =>
	new Set((question.also ?? []).map((asked) => callKey(asked.call)));

/**
 * Whether `question` is covered by a yes given ahead, taking it from `covered` (one yes, one call). A question
 * about any other call ends what is left of the yes: the agent went another way than the card showed.
 */
export const takeCovered = (covered: Set<string> | undefined, question: unknown): boolean => {
	if (!covered || !isToolQuestion(question)) return false;
	if (covered.delete(callKey(question.call))) return true;
	covered.clear();
	return false;
};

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
