<script lang="ts">
	import { createEventDispatcher, getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import dayjs from 'dayjs';
	import relativeTime from 'dayjs/plugin/relativeTime';
	import {
		getSkippedItems,
		type SkippedItem,
		type Connection,
		type Schedule,
		type ScheduleAction
	} from '$lib/apis/cloudSync';
	import { toast } from 'svelte-sonner';
	import { copyToClipboard } from '$lib/utils';
	import Badge from '$lib/components/common/Badge.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import ArrowPath from '$lib/components/icons/ArrowPath.svelte';
	import ExclamationTriangle from '$lib/components/icons/ExclamationTriangle.svelte';
	import Dropdown from '$lib/components/common/Dropdown.svelte';
	import DropdownMenu from '$lib/components/common/DropdownMenu.svelte';
	import { runIsLive, type SchedulePair } from '../utils/cloudSync';
	import { removalTargets, sourceMenu } from './sources';
	import { SOURCE_UNAVAILABLE_MESSAGE } from './syncStatus';
	import {
		runProgress,
		sourceState,
		sourceTiming,
		skippedReason,
		skippedRunKey,
		type SourceState
	} from '../utils/sourceState';

	dayjs.extend(relativeTime);
	const i18n = getContext<Writable<I18n>>('i18n');
	const dispatch = createEventDispatcher<{
		action: { schedules: Schedule[]; action: ScheduleAction | 'delete' };
		reconnect: Connection;
	}>();
	// [Gradient] The inline sync chrome of one cloud source. The slots keep a
	// fixed order (skipped files, action or live progress, status badge, menu)
	// and a minimum width, so nothing moves when a sync starts: the primary
	// button gives way to the progress readout in the same place, and the
	// badge column is wide enough for its common labels in every language.
	// The skipped count comes first, so it never pushes the button out of line.
	// Below `sm` the row stays on one line: the columns drop their minimum
	// width, Sync now becomes an icon and the skipped count loses its words.
	export let knowledgeId: string;
	export let pair: SchedulePair;
	export let writeAccess = false;
	export let busy = false;
	export let isAdmin = false;
	let showMenu = false;
	let showAccessHelp = false;
	const badges: Record<SourceState, { label: string; type: string; definition: string }> = {
		syncing: { label: 'Syncing', type: 'info', definition: 'Syncing: files show up as they land' },
		up_to_date: {
			label: 'Up to date',
			type: 'success',
			definition: 'Up to date: the last check found nothing new'
		},
		partly_synced: {
			label: 'Partly synced',
			type: 'warning',
			definition: 'Partly synced: some files were skipped, see details'
		},
		scheduled: {
			label: 'Scheduled',
			type: 'muted',
			definition: 'Scheduled: waiting for the first sync'
		},
		paused: {
			label: 'Paused',
			type: 'warning',
			definition: 'Paused: syncing is paused; synced files stay searchable'
		},
		needs_reconnect: {
			label: 'Needs reconnect',
			type: 'error',
			definition: 'Needs reconnect: your {{provider}} sign-in expired; synced files stay searchable'
		},
		source_unavailable: {
			label: 'Source unavailable',
			type: 'error',
			definition: SOURCE_UNAVAILABLE_MESSAGE
		},
		needs_access: {
			label: 'Needs access',
			type: 'error',
			definition: 'Needs access: you can no longer edit this knowledge base'
		},
		error: {
			label: 'Failed',
			type: 'error',
			definition: 'Error: the last sync failed; it will retry automatically'
		}
	};
	const primary = {
		sync_now: 'Sync now',
		reconnect: 'Reconnect',
		resume: 'Resume',
		request_access: 'Request access'
	};
	$: schedule = pair.content ?? pair.acl!;
	$: view = sourceState(pair, schedule.connection);
	$: progress = pair.content ? runProgress(pair.content) : null;
	$: timing = sourceTiming(view, (time) => dayjs(time).locale($i18n.language).fromNow());
	$: badge =
		view.state === 'error' &&
		(schedule.document_count ?? schedule.last_run?.counts?.landed ?? 0) === 0 &&
		(schedule.last_run?.counts?.failed ?? 0) > 0
			? { ...badges.error, definition: 'Failed: no file could be synced; see details' }
			: badges[view.state];
	$: targets = [pair.content, pair.acl].filter((item): item is Schedule => !!item);
	// A queued run shows as syncing but has no run row to cancel yet.
	$: liveTargets = targets.filter((item) => runIsLive(item.last_run));
	$: menu = sourceMenu({
		itemPath: view.itemPath,
		writeAccess,
		isAdmin,
		live: liveTargets.length > 0,
		lifecycle: schedule.lifecycle,
		skipped: pair.content ? view.skipped : 0
	});
	$: expiry = targets.flatMap((item) =>
		typeof item.provider_secret_days_to_expiry === 'number'
			? [item.provider_secret_days_to_expiry]
			: []
	);
	$: details = [
		$i18n.t(badge.definition, { provider: $i18n.t(view.provider) }),
		$i18n.t(timing.lastSync.key, timing.lastSync.values),
		timing.nextCheck ? $i18n.t(timing.nextCheck.key, timing.nextCheck.values) : '',
		view.otherKbs > 0
			? $i18n.t('Also in {{count}} other knowledge bases', { count: view.otherKbs })
			: '',
		expiry.length && Math.min(...expiry) <= 30
			? $i18n.t('Provider credentials expire in {{count}} days. Contact your administrator.', {
					count: Math.min(...expiry)
				})
			: ''
	].filter(Boolean);
	$: skipped = view.skipped;
	let skippedOpen = false;
	let skippedItems: SkippedItem[] = [];
	let skippedError = false;
	let skippedLoading = false;
	let loadedRunKey = '';
	$: runKey = skippedRunKey(pair.content);
	$: if (runKey !== loadedRunKey) {
		skippedItems = [];
		skippedError = false;
		skippedLoading = false;
		if (skippedOpen || !runKey) void loadSkipped(runKey, pair.content);
		else loadedRunKey = '';
	}
	async function loadSkipped(key: string, content: Schedule | undefined) {
		loadedRunKey = key;
		if (!key || !content) return;
		skippedLoading = true;
		skippedError = false;
		try {
			const items = await getSkippedItems(localStorage.token, knowledgeId, content.id);
			if (key === runKey && key === loadedRunKey) skippedItems = items;
		} catch {
			if (key === runKey && key === loadedRunKey) skippedError = true;
		} finally {
			if (key === runKey && key === loadedRunKey) skippedLoading = false;
		}
	}
	const action = (schedules: Schedule[], action: ScheduleAction | 'delete') => {
		showMenu = false;
		dispatch('action', { schedules, action });
	};
	// [Gradient] Where the item lives in the provider, for anyone who can see the row.
	async function copyPath() {
		showMenu = false;
		if (await copyToClipboard(view.itemPath)) toast.success($i18n.t('Path copied'));
		else toast.error($i18n.t('Failed to copy path'));
	}
	function primaryAction() {
		if (view.primary === 'reconnect') dispatch('reconnect', schedule.connection);
		else if (view.primary === 'resume') action(targets, 'resume');
		else if (view.primary === 'sync_now' && pair.content) action([pair.content], 'run');
		else if (view.primary === 'request_access') showAccessHelp = !showAccessHelp;
	}
</script>

<div class="ml-auto flex shrink-0 items-center gap-1.5">
	{#if showAccessHelp}<span class="text-xs text-gray-500" role="status">
			{$i18n.t('Ask the knowledge base owner to restore your edit access, then resume syncing.')}
		</span>{/if}
	{#if skipped > 0}
		<Dropdown
			bind:show={skippedOpen}
			align="end"
			onOpenChange={(open) => {
				if (!open && skippedError) loadedRunKey = '';
			}}
		>
			<button
				type="button"
				class="flex items-center gap-0.5 text-xs text-amber-700 hover:underline dark:text-amber-300"
				aria-label={$i18n.t('{{n}} files skipped', { n: skipped })}
				><ExclamationTriangle className="size-3.5 sm:hidden" /><span class="sm:hidden"
					>{skipped}</span
				><span class="hidden sm:inline">{$i18n.t('{{n}} files skipped', { n: skipped })}</span
				></button
			>
			<div slot="content">
				<DropdownMenu className="max-w-sm p-2 text-xs">
					{#if skippedLoading}<p role="status">{$i18n.t('Loading...')}</p>
					{:else if skippedError}<p role="alert">
							{$i18n.t('Failed to load skipped files. Reopen to try again.')}
						</p>
					{:else}<ul class="list-inside list-disc">
							{#each skippedItems as item}<li>
									{item.name || item.source_id} — {$i18n.t(skippedReason(item.code, item.reason))}
								</li>{/each}
						</ul>
						<p class="mt-1 text-gray-500">
							{$i18n.t('Open the folder to see why each file was skipped.')}
						</p>{/if}
				</DropdownMenu>
			</div>
		</Dropdown>
	{/if}
	<div class="flex items-center justify-end sm:min-w-[9.5rem]">
		{#if view.state === 'syncing'}
			<span
				class="flex items-center gap-1 px-2 py-0.5 text-xs text-gray-500 dark:text-gray-400"
				role="status"
				aria-live="polite"
			>
				<Spinner className="size-3" />
				{#if !progress}
					{$i18n.t('{{count}} documents', { count: view.documents })}
				{/if}
			</span>
		{:else if view.primary === 'sync_now' && writeAccess}
			<Tooltip content={$i18n.t(primary.sync_now)} className="flex sm:hidden">
				<button
					type="button"
					class="rounded-lg border p-1 disabled:opacity-50 dark:border-gray-700"
					aria-label={$i18n.t(primary.sync_now)}
					disabled={busy}
					on:click={primaryAction}><ArrowPath className="size-3.5" /></button
				>
			</Tooltip>
			<button
				type="button"
				class="hidden rounded-lg border px-2 py-0.5 text-xs disabled:opacity-50 sm:block dark:border-gray-700"
				disabled={busy}
				on:click={primaryAction}>{$i18n.t(primary.sync_now)}</button
			>
		{:else if view.primary && (writeAccess || view.primary === 'request_access') && (view.primary !== 'resume' || isAdmin)}
			<button
				type="button"
				class="rounded-lg border px-2 py-0.5 text-xs disabled:opacity-50 dark:border-gray-700"
				disabled={busy}
				on:click={primaryAction}>{$i18n.t(primary[view.primary])}</button
			>
		{/if}
	</div>
	<Tooltip
		content={details.join('<br>')}
		allowHTML={true}
		className="flex justify-end sm:min-w-[8.5rem]"
	>
		<button type="button" aria-label={details[0]}
			><Badge type={badge.type} content={$i18n.t(badge.label)} /></button
		>
	</Tooltip>
	{#if menu.length > 0}
		<Dropdown bind:show={showMenu} align="end">
			<button
				type="button"
				class="rounded-lg px-1.5 py-0.5 text-xs"
				aria-label={$i18n.t('Source actions')}>⋯</button
			>
			<div slot="content">
				<DropdownMenu>
					{#if menu.includes('copy_path')}<button on:click={copyPath}>{$i18n.t('Copy Path')}</button
						>{/if}
					{#if menu.includes('retry_failed') && pair.content}<button
							disabled={busy}
							on:click={() => action([pair.content!], 'retry_failed')}
							>{$i18n.t('Retry failed files')}</button
						>{/if}
					{#if menu.includes('cancel')}<button
							disabled={busy}
							on:click={() => action(liveTargets, 'cancel')}>{$i18n.t('Cancel')}</button
						>{/if}
					{#if menu.includes('pause')}<button
							disabled={busy}
							on:click={() => action(targets, 'suspend')}>{$i18n.t('Pause')}</button
						>{/if}
					{#if menu.includes('resume')}<button
							disabled={busy || schedule.connection.lifecycle !== 'enabled'}
							on:click={() => action(targets, 'resume')}>{$i18n.t('Resume')}</button
						>{/if}
					{#if menu.includes('remove')}<button
							disabled={busy}
							on:click={() => action(removalTargets(pair), 'delete')}>{$i18n.t('Remove')}</button
						>{/if}
				</DropdownMenu>
			</div>
		</Dropdown>
	{/if}
</div>
