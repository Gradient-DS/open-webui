import { expect, it, vi } from 'vitest';
import { render } from 'svelte/server';
import { writable } from 'svelte/store';
import { createInstance } from 'i18next';
import en from '$lib/i18n/locales/en-US/translation.json';
import nl from '$lib/i18n/locales/nl-NL/translation.json';
import { TOOL_QUESTION, type ToolQuestion } from '$lib/utils/toolQuestions';
import ToolQuestionCard from './ToolQuestion.svelte';

vi.mock('$lib/apis/toolSources', () => ({ getToolSources: vi.fn(async () => []) }));

const question: ToolQuestion = {
	id: 'root:4',
	call: {
		id: 'c2',
		name: 'my_cal_add_event',
		arguments: { title: 'Dentist <b>at</b> nine', when: { date: '2026-12-03' } }
	},
	source: '00000000-0000-4000-8000-000000000031',
	server: 'my_cal',
	tool: 'add-event',
	description: 'Add an event to the calendar.'
};

const show = async (shown: ToolQuestion, language = 'en-US') => {
	const i18n = createInstance();
	await i18n.init({
		lng: language,
		returnEmptyString: false,
		keySeparator: false,
		nsSeparator: false,
		interpolation: { escapeValue: false },
		resources: { 'en-US': { translation: en }, 'nl-NL': { translation: nl } }
	});
	return render(ToolQuestionCard, {
		props: { messageId: 'a1', question: shown },
		context: new Map<string, unknown>([
			['i18n', writable(i18n)],
			[TOOL_QUESTION, vi.fn()]
		])
	}).body;
};

it.each([
	['en-US', 'Allow my_cal to run add-event?', '>Yes<', '>No<'],
	['nl-NL', 'Mag my_cal add-event uitvoeren?', '>Ja<', '>Nee<']
])(
	'words the question from the call and offers Yes and No (%s)',
	async (language, title, yes, no) => {
		const body = await show(question, language);
		expect(body).toContain(title);
		expect(body).toContain(yes);
		expect(body).toContain(no);
		expect(body).toContain('Add an event to the calendar.');
	}
);

it('shows every value as text, never as markup', async () => {
	const body = await show(question);
	expect(body).toContain('Dentist &lt;b>at&lt;/b> nine');
	expect(body).toContain('{"date":"2026-12-03"}');
	expect(body).not.toContain('<b>at</b>');
});

it('names the tool alone when the called name matches none of the chosen servers', async () => {
	const body = await show({ ...question, source: null, server: null, tool: 'other_tool' });
	expect(body).toContain('Allow the assistant to run other_tool?');
});

it.each([
	['en-US', 'The assistant then also wants to run:', '>Yes to all 3<'],
	['nl-NL', 'De assistent wil daarna ook uitvoeren:', '>Ja op alle 3<']
])(
	'lists the calls that follow and offers one yes for all (%s)',
	async (language, heading, all) => {
		const next = (id: string, title: string) => ({
			...question,
			call: { id, name: 'my_cal_add_event', arguments: { title } }
		});
		const body = await show(
			{ ...question, also: [next('c3', 'Second <i>visit</i>'), next('c4', 'Third visit')] },
			language
		);
		expect(body).toContain(heading);
		expect(body).toContain(all);
		expect(body).toContain('Second &lt;i>visit&lt;/i>');
		expect(body).toContain('Third visit');
	}
);

it('offers no yes to all for a single call', async () => {
	const body = await show({ ...question, also: [] });
	expect(body).not.toContain('Yes to all');
	expect(body).not.toContain('also wants to run');
});
