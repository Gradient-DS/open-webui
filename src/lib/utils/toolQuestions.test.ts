import { expect, it } from 'vitest';
import {
	coveredAhead,
	isToolQuestion,
	shownValue,
	takeCovered,
	waitingQuestion,
	type ToolQuestion
} from './toolQuestions';

const question: ToolQuestion = {
	id: 'root:4',
	call: { id: 'c2', name: 'my_cal_add_event', arguments: { title: 'Dentist' } },
	source: 'server-1',
	server: 'my_cal',
	tool: 'add-event',
	description: 'Add an event.'
};

it('finds the question waiting on the shown branch, and only there', () => {
	const history = {
		currentId: 'a1',
		messages: {
			u1: { id: 'u1', parentId: null, role: 'user' },
			a1: { id: 'a1', parentId: 'u1', role: 'assistant', question },
			a0: { id: 'a0', parentId: 'u1', role: 'assistant', question: null }
		}
	};
	expect(waitingQuestion(history)).toEqual({ messageId: 'a1', question });
	expect(waitingQuestion({ ...history, currentId: 'a0' })).toBeNull();
	expect(waitingQuestion(null)).toBeNull();
	// A malformed stored value is no question: nothing is held back for it.
	expect(
		waitingQuestion({
			currentId: 'a1',
			messages: { a1: { id: 'a1', parentId: null, role: 'assistant', question: { id: 'x' } } }
		})
	).toBeNull();
});

it('shows text as written and anything else as JSON', () => {
	expect(shownValue('Dentist')).toBe('Dentist');
	expect(shownValue(3)).toBe('3');
	expect(shownValue({ at: [1, 2] })).toBe('{"at":[1,2]}');
	expect(isToolQuestion(question)).toBe(true);
	expect(isToolQuestion({ id: 'root:4' })).toBe(false);
});

it('a yes to all covers each listed call once, with exactly the values the card showed', () => {
	const asked = (id: string, title: string): ToolQuestion => ({
		...question,
		id: `root:${id}`,
		call: { id, name: 'my_cal_add_event', arguments: { title } }
	});
	const card = { ...question, also: [asked('c3', 'Second'), asked('c4', 'Third')] };

	const covered = coveredAhead(card);
	expect(takeCovered(covered, asked('c3', 'Second'))).toBe(true);
	// One yes, one call: the same question a second time is asked again.
	expect(takeCovered(covered, asked('c3', 'Second'))).toBe(false);
	// Asking about anything else ended what was left of the yes.
	expect(takeCovered(covered, asked('c4', 'Third'))).toBe(false);

	// The same call id with other values is not what the user said yes to.
	expect(takeCovered(coveredAhead(card), asked('c3', 'Changed'))).toBe(false);
	// The card's own call is answered by the click itself, and no card or no yes covers nothing.
	expect(takeCovered(coveredAhead(card), question)).toBe(false);
	expect(takeCovered(coveredAhead(card), null)).toBe(false);
	expect(takeCovered(undefined, asked('c3', 'Second'))).toBe(false);
	expect(coveredAhead(question).size).toBe(0);
});
