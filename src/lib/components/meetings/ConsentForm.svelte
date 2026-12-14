<script lang="ts">
	// [Gradient] Vergadering: the start card. Consent before anything is recorded (D2, D20); the
	// microphone is chosen and tested here, so a silent or wrong one shows before the meeting starts.
	import { getContext, onDestroy, onMount, untrack } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as i18nType } from 'i18next';

	import Checkbox from '$lib/components/common/Checkbox.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import ChevronDown from '$lib/components/icons/ChevronDown.svelte';
	import ChevronUp from '$lib/components/icons/ChevronUp.svelte';
	import { config } from '$lib/stores';
	import {
		audioCapabilities,
		listMicrophones,
		micConstraints,
		type AudioSource,
		type Microphone
	} from './audio';
	import { AUTO_LANGUAGE, MEETING_LANGUAGES, defaultMeetingLanguage } from './meeting';
	import { rmsOf } from './recorder';
	import { ACCENT } from './styles';

	const i18n: Writable<i18nType> = getContext('i18n');

	let {
		source = 'room',
		title = $bindable(''),
		onStart,
		onCancel,
		resume = false
	}: {
		/** The start card the user chose on the meetings page. */
		source?: 'room' | 'online';
		title?: string;
		onStart: (source: AudioSource, micId: string | null, language: string) => Promise<void>;
		onCancel: () => void;
		/** Continuing an interrupted meeting: its consent, title and language stand, only the source is asked. */
		resume?: boolean;
	} = $props();

	let consented = $state(untrack(() => resume));
	let starting = $state(false);
	let showOptions = $state(false);

	// The language spoken in the meeting: detected by the transcriber unless the user names one.
	let language = $state(
		untrack(() => defaultMeetingLanguage($config?.features?.meeting_default_language))
	);
	const languageLabel = $derived(
		MEETING_LANGUAGES.find((option) => option.code === language)?.label ??
			$i18n.t('Detect automatically')
	);

	// Tab audio needs Chromium on a desktop; elsewhere only the microphone is offered.
	const can = audioCapabilities(typeof navigator !== 'undefined' ? navigator : undefined);
	// An online meeting records the tab plus the microphone, unless the user wants the tab only.
	let tabOnly = $state(false);
	// Resuming asks for the source again, as before.
	let resumeSource = $state<AudioSource>(can.tabAudio ? 'mixed' : 'microphone');
	const chosen = $derived<AudioSource>(
		resume
			? resumeSource
			: source === 'online' && can.tabAudio
				? tabOnly
					? 'display'
					: 'mixed'
				: 'microphone'
	);
	const usesMicrophone = $derived(chosen !== 'display');
	const usesTab = $derived(chosen !== 'microphone');

	// The microphone to record: the one chosen last time on this device while it is still there,
	// else the system default.
	const MIC_KEY = 'meetings.microphone';
	let microphones = $state<Microphone[]>([]);
	let micId = $state<string | null>(null);
	let choosingMic = $state(false);
	const refreshMicrophones = async () => {
		try {
			microphones = await listMicrophones();
		} catch {
			microphones = [];
		}
		let saved: string | null = null;
		try {
			saved = localStorage.getItem(MIC_KEY);
		} catch {
			// Storage blocked: the default it is.
		}
		const ids = microphones.map((mic) => mic.id);
		micId = micId && ids.includes(micId) ? micId : saved && ids.includes(saved) ? saved : null;
	};
	const chooseMicrophone = (id: string) => {
		micId = id;
		try {
			localStorage.setItem(MIC_KEY, id);
		} catch {
			// Remembering is a convenience only.
		}
		startPreview();
	};

	// The microphone check: a short-lived preview stream, closed before the recording opens its own.
	type Heard = 'waiting' | 'ok' | 'silent' | 'denied';
	const SIGNAL_RMS = 0.01;
	const SILENT_AFTER_MS = 4000;
	let heard = $state<Heard>('waiting');
	let level = $state(0);
	let deviceLabel = $state('');
	let preview: MediaStream | null = null;
	let previewContext: AudioContext | null = null;
	let sampler: ReturnType<typeof setInterval> | null = null;
	let previewRun = 0;
	let destroyed = false;

	const stopPreview = () => {
		previewRun += 1;
		if (sampler) clearInterval(sampler);
		sampler = null;
		for (const track of preview?.getTracks() ?? []) track.stop();
		preview = null;
		previewContext?.close().catch(() => {});
		previewContext = null;
		level = 0;
	};

	const startPreview = async () => {
		stopPreview();
		if (destroyed || !usesMicrophone) return;
		const run = previewRun;
		heard = 'waiting';
		// The check must test the microphone the recording will use.
		const testing = micId;
		let stream: MediaStream;
		try {
			stream = await navigator.mediaDevices.getUserMedia({
				audio: micConstraints(testing, chosen === 'microphone')
			});
		} catch (error) {
			console.error(error);
			if (run === previewRun) heard = 'denied';
			return;
		}
		if (run !== previewRun || destroyed) {
			for (const track of stream.getTracks()) track.stop();
			return;
		}
		preview = stream;
		deviceLabel = stream.getAudioTracks()[0]?.label ?? '';
		// With permission granted the device list carries ids and names, so the microphone chosen
		// last time can be found only now. When that is another one, test that one instead.
		await refreshMicrophones();
		if (run !== previewRun) return;
		if (micId !== testing) {
			startPreview();
			return;
		}

		previewContext = new AudioContext();
		const analyser = previewContext.createAnalyser();
		previewContext.createMediaStreamSource(stream).connect(analyser);
		previewContext.resume().catch(() => {});
		const data = new Uint8Array(analyser.fftSize);
		const since = performance.now();
		let signalled = false;
		sampler = setInterval(() => {
			analyser.getByteTimeDomainData(data);
			const rms = rmsOf(data);
			level = level * 0.6 + Math.min(1, rms * 12) * 0.4;
			if (rms > SIGNAL_RMS) {
				signalled = true;
				heard = 'ok';
			} else if (!signalled && performance.now() - since > SILENT_AFTER_MS) {
				heard = 'silent';
			}
		}, 100);
	};

	// A page opened without a click may start its audio context suspended: the first click wakes it.
	const wake = () => previewContext?.resume().catch(() => {});

	// A microphone plugged in or out can change the choice; the check follows it.
	const onDeviceChange = async () => {
		const before = micId;
		await refreshMicrophones();
		if (micId !== before && preview) startPreview();
	};

	onMount(() => {
		startPreview();
		navigator.mediaDevices?.addEventListener?.('devicechange', onDeviceChange);
	});

	onDestroy(() => {
		destroyed = true;
		stopPreview();
		navigator.mediaDevices?.removeEventListener?.('devicechange', onDeviceChange);
	});

	// Switching between tab only and tab plus microphone starts or stops the check.
	let previewFor = untrack(() => usesMicrophone);
	$effect(() => {
		const wanted = usesMicrophone;
		if (wanted === previewFor) return;
		previewFor = wanted;
		untrack(() => (wanted ? startPreview() : stopPreview()));
	});

	const resumeOptions = $derived(
		[
			{ value: 'microphone' as AudioSource, label: $i18n.t('Microphone'), tab: false },
			{ value: 'mixed' as AudioSource, label: $i18n.t('Microphone + tab'), tab: true },
			{ value: 'display' as AudioSource, label: $i18n.t('Tab or window only'), tab: true }
		].filter((option) => can.tabAudio || !option.tab)
	);

	const start = async () => {
		if (!consented || starting) return;
		// The recording opens its own stream; this click must reach it without waiting.
		stopPreview();
		starting = true;
		try {
			await onStart(chosen, usesMicrophone ? micId : null, language);
		} finally {
			starting = false;
			// Still here: the start did not go through, so the check runs again.
			if (!destroyed) startPreview();
		}
	};

	const selectClass =
		'w-full rounded-lg bg-gray-50 px-3 py-2 text-sm text-gray-800 outline-hidden dark:bg-gray-850 dark:text-gray-200';
</script>

<svelte:window onpointerdown={wake} />

<div
	class="mx-auto w-full max-w-xl rounded-2xl border border-gray-100 p-6 md:p-8 dark:border-gray-850"
>
	<h1 class="text-2xl font-medium text-gray-900 dark:text-gray-100">
		{resume
			? $i18n.t('Continue recording')
			: source === 'online'
				? $i18n.t('Record an online meeting')
				: $i18n.t('Record in the room')}
	</h1>

	{#if !resume}
		<label class="mt-6 block">
			<span class="mb-2 block text-sm font-medium text-gray-800 dark:text-gray-200">
				{$i18n.t('Title (optional)')}
			</span>
			<input
				class="w-full rounded-lg bg-gray-50 px-4 py-2 text-sm outline-hidden dark:bg-gray-850 dark:text-gray-300"
				type="text"
				maxlength="200"
				bind:value={title}
				placeholder={$i18n.t('Otherwise we choose a title')}
			/>
		</label>
	{:else}
		<label class="mt-6 block">
			<span class="mb-2 block text-sm font-medium text-gray-800 dark:text-gray-200">
				{$i18n.t('Record from')}
			</span>
			<select class={selectClass} bind:value={resumeSource}>
				{#each resumeOptions as option (option.value)}
					<option value={option.value}>{option.label}</option>
				{/each}
			</select>
		</label>
	{/if}

	{#if usesMicrophone}
		<div class="mt-4 rounded-xl bg-gray-50 px-4 py-3 dark:bg-gray-850">
			<div class="flex items-center gap-3">
				<div class="flex h-6 w-7 shrink-0 items-end gap-[3px]" aria-hidden="true">
					{#each [0.55, 0.85, 1, 0.7, 0.9] as weight, index (index)}
						<div
							class="w-1 rounded-full transition-[height] duration-100 {heard === 'ok'
								? 'bg-sky-500 dark:bg-sky-400'
								: 'bg-gray-300 dark:bg-gray-600'}"
							style="height: {Math.round(20 + Math.min(1, level * weight) * 80)}%;"
						></div>
					{/each}
				</div>

				<div class="min-w-0 flex-1" aria-live="polite">
					<div class="text-sm font-medium text-gray-900 dark:text-gray-100">
						{heard === 'ok'
							? $i18n.t('We can hear you!')
							: heard === 'silent'
								? $i18n.t('We hear nothing, choose another microphone')
								: heard === 'denied'
									? $i18n.t('No access to the microphone')
									: $i18n.t('Checking the microphone…')}
					</div>
					<div class="truncate text-xs text-gray-500">
						{heard === 'denied'
							? $i18n.t('Allow this site to use your microphone in the browser settings.')
							: deviceLabel}
					</div>
				</div>

				{#if heard === 'denied'}
					<button
						type="button"
						class="shrink-0 rounded-lg px-2 py-1 text-sm text-gray-700 underline underline-offset-2 hover:text-gray-900 dark:text-gray-300 dark:hover:text-white"
						onclick={startPreview}
					>
						{$i18n.t('Try again')}
					</button>
				{/if}
				{#if microphones.length > 1}
					<button
						type="button"
						class="shrink-0 rounded-lg px-2 py-1 text-sm text-gray-700 underline underline-offset-2 hover:text-gray-900 dark:text-gray-300 dark:hover:text-white"
						aria-expanded={choosingMic}
						onclick={() => (choosingMic = !choosingMic)}
					>
						{$i18n.t('Change')}
					</button>
				{/if}
			</div>

			{#if choosingMic && microphones.length > 1}
				<select
					class="mt-3 w-full rounded-lg bg-white px-3 py-2 text-sm text-gray-800 outline-hidden dark:bg-gray-900 dark:text-gray-200"
					aria-label={$i18n.t('Microphone')}
					value={micId ?? microphones[0].id}
					onchange={(event) => {
						chooseMicrophone((event.target as HTMLSelectElement).value);
						choosingMic = false;
					}}
				>
					{#each microphones as mic (mic.id)}
						<option value={mic.id}>{mic.label || $i18n.t('Microphone')}</option>
					{/each}
				</select>
			{/if}
		</div>
	{/if}

	{#if usesTab}
		<div class="mt-3 text-xs leading-5 text-gray-500">
			{$i18n.t('Choose the browser tab of your call and turn on "Share tab audio".')}
			{#if can.windows}
				{$i18n.t(
					'Using the Teams app? Then choose "Entire screen" and turn on "Share system audio".'
				)}
			{/if}
		</div>
	{:else if source === 'online' && !can.tabAudio && !resume}
		<div class="mt-3 text-xs leading-5 text-gray-500">
			{$i18n.t(
				'Recording an online meeting from a browser tab works in Chrome or Edge on a computer.'
			)}
		</div>
	{/if}

	{#if !resume}
		<div
			class="mt-5 flex cursor-pointer items-start gap-3 rounded-lg outline-hidden focus-visible:ring-2 focus-visible:ring-gray-400"
			role="checkbox"
			tabindex="0"
			aria-checked={consented}
			onclick={() => (consented = !consented)}
			onkeydown={(event) => {
				if (event.key === ' ' || event.key === 'Enter') {
					event.preventDefault();
					consented = !consented;
				}
			}}
		>
			<span class="mt-0.5 pointer-events-none">
				<Checkbox state={consented ? 'checked' : 'unchecked'} />
			</span>
			<span>
				<span class="block text-sm font-medium text-gray-900 dark:text-gray-100">
					{$i18n.t('Everyone knows this conversation is being recorded')}
				</span>
				<span class="mt-0.5 block text-xs leading-5 text-gray-500">
					{$i18n.t(
						'The audio is deleted as soon as the report is ready. Only you can see the report.'
					)}
				</span>
			</span>
		</div>
	{/if}

	<button
		type="button"
		class="mt-6 flex w-full items-center justify-center gap-2 rounded-full px-4 py-2.5 text-sm font-medium transition {consented
			? ACCENT
			: 'cursor-not-allowed border border-transparent bg-gray-100 text-gray-500 dark:bg-gray-850 dark:text-gray-400'}"
		disabled={!consented || starting}
		onclick={start}
	>
		{#if starting}<Spinner className="size-3.5" />{/if}
		{#if resume}
			{$i18n.t('Continue recording')}
		{:else}
			{$i18n.t('Start recording')}
		{/if}
	</button>

	{#if resume}
		<button
			type="button"
			class="mt-2 w-full rounded-full px-4 py-2 text-sm text-gray-700 transition hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-gray-850"
			onclick={onCancel}
		>
			{$i18n.t('Cancel')}
		</button>
		<div class="mt-3 text-xs leading-5 text-gray-500">
			{$i18n.t(
				'Speakers in the new part continue as new speakers (e.g. Speaker 3); rename them to merge them with earlier ones.'
			)}
		</div>
	{:else}
		<button
			type="button"
			class="mt-5 flex items-center gap-1.5 rounded-lg text-sm text-gray-500 transition hover:text-gray-800 dark:hover:text-gray-200"
			aria-expanded={showOptions}
			onclick={() => (showOptions = !showOptions)}
		>
			{$i18n.t('More options')} · {$i18n.t('Language')}: {languageLabel}
			{#if showOptions}
				<ChevronUp className="size-3" strokeWidth="2.5" />
			{:else}
				<ChevronDown className="size-3" strokeWidth="2.5" />
			{/if}
		</button>

		{#if showOptions}
			<div class="mt-3 flex flex-col gap-3">
				<label class="block">
					<span class="mb-1.5 block text-xs text-gray-500">{$i18n.t('Spoken language')}</span>
					<select class={selectClass} bind:value={language}>
						<option value={AUTO_LANGUAGE}>{$i18n.t('Detect automatically')}</option>
						{#each MEETING_LANGUAGES as option (option.code)}
							<option value={option.code}>{option.label}</option>
						{/each}
					</select>
				</label>

				{#if source === 'online' && can.tabAudio}
					<label
						class="flex cursor-pointer items-start gap-2 text-sm text-gray-800 dark:text-gray-200"
					>
						<input type="checkbox" class="mt-1" bind:checked={tabOnly} />
						<span>
							{$i18n.t('Only the audio of the browser tab')}
							<span class="block text-xs leading-5 text-gray-500">
								{$i18n.t('Without your microphone, for example when you only listen.')}
							</span>
						</span>
					</label>
				{/if}
			</div>
		{/if}
	{/if}

	{#if can.mobile}
		<div class="mt-4 text-xs leading-5 text-gray-500">
			{$i18n.t('Keep your screen on during the recording.')}
		</div>
	{/if}
</div>
