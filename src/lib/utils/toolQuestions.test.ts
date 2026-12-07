import { expect, it } from 'vitest';
import { isToolQuestion, shownValue, waitingQuestion, type ToolQuestion } from './toolQuestions';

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
