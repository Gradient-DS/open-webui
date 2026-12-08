<script lang="ts">
	// [Gradient] Vergadering: the catalog model meeting inputs run on (summary, title, transcript
	// cleanup, speaker names, prompts). Empty leaves it to the chat default.
	import { toast } from 'svelte-sonner';
	import { onMount, getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as i18nType } from 'i18next';

	import { getMeetingsConfig, setMeetingsConfig } from '$lib/apis/configs';
	import { models } from '$lib/stores';

	import Spinner from '$lib/components/common/Spinner.svelte';
	import AdminSettingRow from './AdminSettingRow.svelte';
	import AdminSettingSection from './AdminSettingSection.svelte';

	const i18n = getContext<Writable<i18nType>>('i18n');

	export let saveHandler: () => void = () => {};

	const selectClass =
		'w-full max-w-sm h-7 rounded-lg border border-gray-100/50 bg-gray-50/40 px-2 text-xs text-gray-700 outline-hidden transition-colors focus:border-blue-400 dark:border-white/[0.04] dark:bg-white/[0.03] dark:text-gray-300 dark:focus:border-blue-500';

	let loaded = false;
	let model = '';

	// The catalog's own models: assistants run on one of these and cannot be chosen themselves.
	$: choices = ($models ?? [])
		.filter((entry) => !entry?.info?.base_model_id)
		.map((entry) => ({ id: entry.id, name: entry.name || entry.id }));
	$: unlisted = model !== '' && choices.length > 0 && !choices.some((entry) => entry.id === model);

	const save = async () => {
		const saved = await setMeetingsConfig(localStorage.token, { MEETING_MODEL: model }).catch(
			() => null
		);
		if (saved) {
			model = saved.MEETING_MODEL;
			saveHandler();
		} else {
			toast.error($i18n.t('Failed to save meeting settings'));
		}
	};

	onMount(async () => {
		try {
			model = (await getMeetingsConfig(localStorage.token)).MEETING_MODEL ?? '';
		} catch {
			toast.error($i18n.t('Failed to load meeting settings'));
		} finally {
			loaded = true;
		}
	});
</script>

<form class="flex h-full flex-col justify-between text-sm" on:submit|preventDefault={save}>
	<h2 class="text-sm font-medium text-gray-900 dark:text-white mb-4">
		{$i18n.t('Meetings')}
	</h2>

	<div class="flex-1 min-h-0 overflow-y-auto scrollbar-hover pr-1.5">
		{#if !loaded}
			<div class="flex h-full justify-center">
				<div class="my-auto">
					<Spinner className="size-6" />
				</div>
			</div>
		{:else}
			<AdminSettingSection title={$i18n.t('Meetings')} first>
				<AdminSettingRow
					label={$i18n.t('Meeting model')}
					description={unlisted
						? $i18n.t('This model is no longer available. Meetings use the default chat model.')
						: $i18n.t(
								'Writes the summary, the title and answers to prompts, and cleans up the transcript. Choose a model that writes good Dutch.'
							)}
					let:labelId
				>
					<select class={selectClass} aria-labelledby={labelId} bind:value={model}>
						<option value="">{$i18n.t('Default chat model')}</option>
						{#if unlisted}
							<option value={model}>{model}</option>
						{/if}
						{#each choices as entry (entry.id)}
							<option value={entry.id}>{entry.name}</option>
						{/each}
					</select>
				</AdminSettingRow>
			</AdminSettingSection>
		{/if}
	</div>

	{#if loaded}
		<div class="flex justify-end pt-6 text-sm font-normal">
			<button
				class="px-3.5 py-1.5 text-sm font-normal bg-black hover:bg-gray-900 text-white dark:bg-white dark:text-black dark:hover:bg-gray-100 transition rounded-full"
				type="submit"
			>
				{$i18n.t('Save')}
			</button>
		</div>
	{/if}
</form>
