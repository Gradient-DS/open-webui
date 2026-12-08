<script lang="ts">
	// [Gradient] Vergadering: the start page. Two ways to start a recording, then the caller's own
	// meetings (no sharing, D15).
	import { getContext, onMount } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as i18nType } from 'i18next';
	import { toast } from 'svelte-sonner';

	import { goto } from '$app/navigation';
	import dayjs from '$lib/dayjs';
	import { config, mobile, showSidebar } from '$lib/stores';
	import { deleteMeeting } from '$lib/apis/meetings';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import EllipsisHorizontal from '$lib/components/icons/EllipsisHorizontal.svelte';
	import Search from '$lib/components/icons/Search.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';
	import SidebarIcon from '$lib/components/icons/Sidebar.svelte';
	import MeetingMenu from './MeetingMenu.svelte';
	import StartCard from './StartCard.svelte';
	import { audioCapabilities } from './audio';
	import { partStore } from './parts';
	import { forgetMeeting, meetingList, refreshMeetings } from './list';
	import { dayjsLocale, listMeetings, statusLabelKey, type MeetingSummary } from './meeting';

	const i18n: Writable<i18nType> = getContext('i18n');

	let failed = $state(false);
	// A revisit shows the kept list at once; the refresh on mount updates it.
	const meetings = $derived($meetingList ?? (failed ? [] : null));
	let query = $state('');
	let deleting = $state<MeetingSummary | null>(null);
	let showDelete = $state(false);
	let openMenuId = $state<string | null>(null);

	// Tab audio needs Chromium on a desktop; elsewhere the online card is greyed out.
	const can = audioCapabilities(typeof navigator !== 'undefined' ? navigator : undefined);

	const locale = $derived(dayjsLocale($i18n.languages, dayjs.Ls));
	const visible = $derived(
		listMeetings(meetings ?? [], { query, status: null, sort: 'created_at', ascending: false })
	);

	const dateLabel = (meeting: MeetingSummary) => {
		const created = dayjs(meeting.created_at).locale(locale);
		const time = created.format('LT');
		if (created.isSame(dayjs(), 'day')) return `${$i18n.t('Today')} · ${time}`;
		if (created.isSame(dayjs().subtract(1, 'day'), 'day'))
			return `${$i18n.t('Yesterday')} · ${time}`;
		return `${created.format('LL')} · ${time}`;
	};

	const open = (meeting: MeetingSummary) =>
		goto(`/meetings/${encodeURIComponent(meeting.thread_id)}`);

	const load = async () => {
		try {
			await refreshMeetings(localStorage.token);
			failed = false;
		} catch (error) {
			console.error(error);
			failed = true;
		}
	};

	const remove = async () => {
		const target = deleting;
		if (!target) return;
		try {
			await deleteMeeting(localStorage.token, target.thread_id);
			await partStore().remove(target.thread_id);
			forgetMeeting(target.thread_id);
			toast.success($i18n.t('Meeting deleted'));
		} catch (error) {
			toast.error(`${(error as Error)?.message ?? error}`);
		}
		deleting = null;
	};

	onMount(load);
</script>

<ConfirmDialog
	bind:show={showDelete}
	title={$i18n.t('Delete meeting?')}
	message={$i18n.t(
		'The transcript and all outputs of this meeting are deleted. This cannot be undone.'
	)}
	confirmLabel={$i18n.t('Delete')}
	onConfirm={remove}
/>

<div class="w-full min-h-full h-full">
	{#if $mobile}
		<div class="{$showSidebar ? 'md:hidden' : ''} flex items-center mb-1">
			<Tooltip content={$showSidebar ? $i18n.t('Close Sidebar') : $i18n.t('Open Sidebar')}>
				<button
					class="cursor-pointer flex rounded-lg hover:bg-gray-100 dark:hover:bg-gray-850 transition"
					aria-label={$showSidebar ? $i18n.t('Close Sidebar') : $i18n.t('Open Sidebar')}
					onclick={() => showSidebar.set(!$showSidebar)}
				>
					<div class="self-center p-1.5">
						<SidebarIcon className="size-4" />
					</div>
				</button>
			</Tooltip>
		</div>
	{/if}

	<div class="mx-auto w-full max-w-4xl px-2 pt-4 pb-10 md:pt-8">
		<h1 class="text-2xl font-medium text-gray-900 dark:text-gray-100">{$i18n.t('Meetings')}</h1>
		<div class="mt-1 text-sm text-gray-500">
			{$i18n.t('Record a conversation and get a summary straight away.')}
		</div>
		{#if $config?.features?.meeting_knowledge_sync}
			<div class="mt-1 text-sm text-gray-500">
				{$i18n.t('Your reports are also kept in Knowledge, under')}
				<a
					href="/workspace/knowledge"
					class="rounded underline underline-offset-2 transition hover:text-gray-900 dark:hover:text-gray-100"
					>{$i18n.t('Meetings')}</a
				>{$i18n.t(', so you can use them in a chat.')}
			</div>
		{/if}

		<div class="mt-6 grid gap-3 sm:grid-cols-2">
			<StartCard
				primary
				href="/meetings/new?source=room"
				title={$i18n.t('Record in the room')}
				description={$i18n.t("With this device's microphone")}
				illustration="room"
			/>
			<StartCard
				href={can.tabAudio ? '/meetings/new?source=online' : null}
				title={$i18n.t('Record an online meeting')}
				description={$i18n.t('Teams, Meet or Zoom in a browser tab')}
				hint={can.tabAudio
					? null
					: $i18n.t('Not available in this browser. Use Chrome or Edge on a computer.')}
				illustration="online"
			/>
		</div>

		<div class="mt-10 flex flex-wrap items-center justify-between gap-2">
			<h2 class="text-lg font-medium text-gray-900 dark:text-gray-100">{$i18n.t('Recent')}</h2>

			<div
				class="flex h-9 w-full items-center rounded-xl border border-gray-100 px-3 sm:w-64 dark:border-gray-850"
			>
				<Search className="size-3.5 shrink-0 text-gray-500" />
				<input
					class="ml-2 w-full bg-transparent text-sm outline-hidden"
					bind:value={query}
					aria-label={$i18n.t('Search Meetings')}
					placeholder={$i18n.t('Search Meetings')}
				/>
				{#if query}
					<button
						class="p-0.5 rounded-full hover:bg-gray-100 dark:hover:bg-gray-900 transition"
						aria-label={$i18n.t('Clear search')}
						onclick={() => (query = '')}
					>
						<XMark className="size-3" strokeWidth="2" />
					</button>
				{/if}
			</div>
		</div>

		<div class="mt-3">
			{#if meetings === null}
				<div class="flex justify-center py-10"><Spinner className="size-4" /></div>
			{:else if visible.length > 0}
				<div class="flex flex-col gap-2">
					{#each visible as meeting (meeting.thread_id)}
						<!-- The row opens the meeting; its menu is a separate button inside it. -->
						<div
							role="link"
							tabindex="0"
							class="group flex w-full cursor-pointer items-center gap-3 rounded-2xl border border-gray-100 px-4 py-3 text-left transition hover:bg-gray-50 focus-visible:bg-gray-50 outline-hidden dark:border-gray-850 dark:hover:bg-gray-900 dark:focus-visible:bg-gray-900"
							onclick={() => open(meeting)}
							onkeydown={(event) => {
								if (event.target !== event.currentTarget) return;
								if (event.key === 'Enter' || event.key === ' ') {
									event.preventDefault();
									open(meeting);
								}
							}}
						>
							<div class="min-w-0 flex-1">
								<div
									dir="auto"
									class="truncate text-sm font-medium text-gray-900 dark:text-gray-100"
								>
									{meeting.title || $i18n.t('Untitled meeting')}
								</div>
								<div class="mt-0.5 truncate text-xs text-gray-500">{dateLabel(meeting)}</div>
							</div>

							{#if statusLabelKey(meeting.status)}
								<span
									class="shrink-0 rounded-full bg-gray-100 px-2.5 py-0.5 text-xs font-medium text-gray-700 dark:bg-gray-850 dark:text-gray-300"
								>
									{$i18n.t(statusLabelKey(meeting.status) ?? '')}
								</span>
							{/if}

							<MeetingMenu
								show={openMenuId === meeting.thread_id}
								onDelete={() => {
									deleting = meeting;
									showDelete = true;
								}}
								onChange={(isOpen) => (openMenuId = isOpen ? meeting.thread_id : null)}
							>
								<button
									class="flex size-7 shrink-0 items-center justify-center rounded-lg text-gray-500 transition hover:bg-gray-100 hover:text-gray-800 dark:hover:bg-gray-850 dark:hover:text-gray-200"
									type="button"
									aria-label={$i18n.t('Meeting menu')}
									onclick={(e) => {
										// The Dropdown opens itself on this click; only keep the row from opening.
										e.stopPropagation();
									}}
									onkeydown={(e) => e.stopPropagation()}
								>
									<EllipsisHorizontal className="size-4" />
								</button>
							</MeetingMenu>
						</div>
					{/each}
				</div>
			{:else}
				<div class="py-10 text-center">
					<div class="text-sm text-gray-900 dark:text-gray-100">
						{failed
							? $i18n.t('Meetings could not be loaded.')
							: query
								? $i18n.t('No meetings found')
								: $i18n.t('No meetings yet')}
					</div>
					{#if !failed && !query}
						<div class="mt-1 text-xs text-gray-500">
							{$i18n.t('Start a recording above. Your meetings appear here.')}
						</div>
					{/if}
				</div>
			{/if}
		</div>
	</div>
</div>
