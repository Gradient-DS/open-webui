<script lang="ts" module>
	import { getToolSources, type ToolSource } from '$lib/apis/toolSources';

	// The servers' own names, read once per page: the card names the server as the picker does.
	let servers: Promise<ToolSource[]> | null = null;
	const listedServers = (): Promise<ToolSource[]> => {
		servers ??= getToolSources(localStorage.token).catch(() => {
			servers = null;
			return [];
		});
		return servers;
	};
</script>

<script lang="ts">
	// [Claude] GRA-892: the agent asks before a tool call that changes data. The question carries no words of the
	// agent's (decision 79): the card words it from the call. Yes and No answer it; nothing runs until then.
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { toast } from 'svelte-sonner';
	import {
		TOOL_QUESTION,
		shownValue,
		type AnswerToolQuestion,
		type ToolQuestion
	} from '$lib/utils/toolQuestions';

	let {
		messageId,
		question
	}: {
		messageId: string;
		question: ToolQuestion;
	} = $props();

	const i18n = getContext<Writable<I18n>>('i18n');
	const answer = getContext<AnswerToolQuestion | undefined>(TOOL_QUESTION);

	// The server's own name as the picker lists it, once known; until then its short name.
	let listedName = $state<string | null>(null);
	const serverName = $derived(listedName ?? question.server);
	let busy = $state<boolean | null>(null);
	let refusal = $state<string | null>(null);

	$effect(() => {
		const source = question.source;
		listedName = null;
		if (!source) return;
		let current = true;
		void listedServers().then((sources) => {
			const listed = sources.find((entry) => entry.id === source);
			if (current && listed?.name) listedName = listed.name;
		});
		return () => {
			current = false;
		};
	});

	const values = $derived(Object.entries(question.call.arguments ?? {}));

	async function respond(approve: boolean) {
		if (!answer || busy !== null) return;
		busy = approve;
		refusal = null;
		try {
			const outcome = await answer(messageId, question, approve);
			if (!outcome.ok) {
				if (outcome.ended) toast.error(outcome.message);
				else refusal = outcome.message;
			}
		} finally {
			busy = null;
		}
	}
</script>

<div
	class="tool-question my-2 rounded-xl border border-amber-300/70 bg-amber-50/50 p-3 text-sm dark:border-amber-500/40 dark:bg-amber-500/5"
	role="group"
	aria-label={$i18n.t('The assistant asks before it runs a tool')}
>
	<div class="font-medium text-gray-900 dark:text-gray-100">
		{#if serverName}
			{$i18n.t('Allow {{server}} to run {{tool}}?', { server: serverName, tool: question.tool })}
		{:else}
			{$i18n.t('Allow the assistant to run {{tool}}?', { tool: question.tool })}
		{/if}
	</div>
	{#if question.description}
		<div class="mt-0.5 line-clamp-3 text-xs text-gray-600 dark:text-gray-400">
			{question.description}
		</div>
	{/if}

	{#if values.length > 0}
		<dl
			class="mt-2 grid grid-cols-[minmax(0,auto)_minmax(0,1fr)] gap-x-3 gap-y-1 rounded-lg bg-white/70 px-2.5 py-2 text-xs dark:bg-gray-900/40"
		>
			{#each values as [name, value] (name)}
				<dt class="font-mono text-gray-500 dark:text-gray-400 break-all">{name}</dt>
				<dd class="whitespace-pre-wrap break-words text-gray-900 dark:text-gray-100">
					{shownValue(value)}
				</dd>
			{/each}
		</dl>
	{:else}
		<div class="mt-2 text-xs text-gray-500 dark:text-gray-400">{$i18n.t('No values.')}</div>
	{/if}

	<div class="mt-2 text-xs text-gray-600 dark:text-gray-400">
		{$i18n.t('This tool can change data. Nothing runs until you answer.')}
	</div>

	<div class="mt-2.5 flex items-center gap-2">
		<button
			type="button"
			class="rounded-lg bg-gray-900 px-3 py-1 text-sm font-medium text-white transition hover:bg-gray-800 disabled:opacity-50 dark:bg-white dark:text-gray-900 dark:hover:bg-gray-100"
			disabled={busy !== null || !answer}
			onclick={() => respond(true)}
		>
			{busy === true ? $i18n.t('Sending…') : $i18n.t('Yes')}
		</button>
		<button
			type="button"
			class="rounded-lg border border-gray-300 px-3 py-1 text-sm font-medium text-gray-800 transition hover:bg-gray-100 disabled:opacity-50 dark:border-gray-600 dark:text-gray-200 dark:hover:bg-gray-800"
			disabled={busy !== null || !answer}
			onclick={() => respond(false)}
		>
			{busy === false ? $i18n.t('Sending…') : $i18n.t('No')}
		</button>
	</div>

	{#if refusal}
		<div class="mt-2 text-xs text-red-600 dark:text-red-400" role="alert">{refusal}</div>
	{/if}
</div>
