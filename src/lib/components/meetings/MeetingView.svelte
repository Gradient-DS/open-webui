<script lang="ts">
	// [Gradient] Vergadering: one meeting, rendered from the agent's latest meeting_state snapshot:
	// the start card, the running recording, then the report (summary and transcript).
	import { getContext, onDestroy, onMount, tick, untrack } from 'svelte';
	import { fly } from 'svelte/transition';
	import { cubicOut } from 'svelte/easing';
	import type { Writable } from 'svelte/store';
	import type { i18n as i18nType } from 'i18next';
	import { toast } from 'svelte-sonner';

	import { beforeNavigate, goto, replaceState } from '$app/navigation';
	import dayjs from '$lib/dayjs';
	import { mobile, settings, showSidebar } from '$lib/stores';
	import { updateUserSettings } from '$lib/apis/users';
	import {
		LANGUAGE_UNSUPPORTED,
		MeetingApiError,
		deleteMeeting,
		getMeeting,
		sendMeetingInput,
		startMeeting,
		streamMeetingInput
	} from '$lib/apis/meetings';
	import Markdown from '$lib/components/chat/Messages/Markdown.svelte';
	import Skeleton from '$lib/components/chat/Messages/Skeleton.svelte';
	import { printDocument } from '$lib/utils/documentPrint';
	import { copyToClipboard } from '$lib/utils';

	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import EllipsisHorizontal from '$lib/components/icons/EllipsisHorizontal.svelte';
	import ArrowLeft from '$lib/components/icons/ArrowLeft.svelte';
	import Clipboard from '$lib/components/icons/Clipboard.svelte';
	import Plus from '$lib/components/icons/Plus.svelte';
	import SidebarIcon from '$lib/components/icons/Sidebar.svelte';

	import ConsentForm from './ConsentForm.svelte';
	import DownloadButton from './DownloadButton.svelte';
	import MeetingMenu from './MeetingMenu.svelte';
	import MeetingRecorder from './MeetingRecorder.svelte';
	import { NoAudioTrackError, captureAudio, type AudioSource, type Capture } from './audio';
	import { markdownToDocx } from './docx';
	import { sendWhenIdle } from './recorder';
	import { reduceStream, startStream, type OutputStream } from './stream';
	import { ACCENT } from './styles';
	import { attachesLeft, hasChanges, wordDiff, type DiffOp } from './diff';
	import { finishMeeting } from './finish';
	import { interruptedActions, nextChunkSeq, nextPart, partStore } from './parts';
	import { forgetMeeting } from './list';
	import {
		CONSENT_TEXT_VERSION,
		dayjsLocale,
		draftWithMeeting,
		REVEAL_DURATION_MS,
		revealDelays,
		revealTotalMs,
		durationParts,
		fileStem,
		formatTimestamp,
		groupTurns,
		liveParts,
		meetingTimes,
		metadataMarkdown,
		PROMPT_LIMITS,
		promptsToRun,
		withSavedPrompt,
		withoutSavedPrompt,
		type SavedPrompt,
		outputMarkdown,
		speakerName,
		speakerNames,
		transcriptMarkdown,
		transcriptText,
		withSpeakerNames,
		type ExportLabels,
		type MeetingInput,
		type MeetingMeta,
		type MeetingRead,
		type MeetingState,
		type PromptOutput,
		type OutputKind
	} from './meeting';

	const i18n: Writable<i18nType> = getContext('i18n');
	// Dates in the UI language, whatever the global dayjs locale is.
	const locale = $derived(dayjsLocale($i18n.languages, dayjs.Ls));
	const day = (value?: string | null) => dayjs(value ?? undefined).locale(locale);

	let { id, source = 'room' }: { id: string; source?: 'room' | 'online' } = $props();
	// The route remounts this view per id; `new` stays local after the shallow URL update.
	const initialId = untrack(() => id);

	// The report has two fixed tabs, then one per answer to the user's own prompts (by output id);
	// the agent's other outputs (minutes, action items) are not shown.
	type Tab = string;
	/** Not a tab: the answer to a prompt while it is being written. */
	const ASKING = 'asking';
	type Writing = OutputKind | 'prompt';
	type Pending = { kind: Writing; before: string; since: number; seen: boolean };

	let meetingId = $state<string | null>(initialId === 'new' ? null : initialId);
	let read = $state<MeetingRead | null>(null);
	let loading = $state(initialId !== 'new');
	let capture = $state<Capture | null>(null);
	let titleDraft = $state('');
	let titleFocused = $state(false);
	let titleSent = '';
	let titleTimer: ReturnType<typeof setTimeout> | null = null;
	let showDelete = $state(false);
	let showMenu = $state(false);
	let showChanges = $state(false);
	let tab = $state<Tab>('summary');
	// The "own prompt" form, shown in the content area instead of a tab.
	let composing = $state(false);
	let promptText = $state('');
	let promptName = $state('');
	let askedName = $state('');
	let removingPrompt = $state<PromptOutput | null>(null);
	let showRemovePrompt = $state(false);
	let pending = $state<Pending | null>(null);
	let outputStream = $state<OutputStream | null>(null);
	let streamAbort: AbortController | null = null;
	// Recovery of an interrupted meeting: its parts kept on this device, and the resumed recorder.
	let localParts = $state(0);
	let resuming = $state(false);
	let recovering = $state(false);
	let recorderPart = $state(1);
	let recorderSeq = $state(1);
	let resumedSession = $state(false);
	// A result that lands while the user watches is revealed item by item; opening one never animates.
	let reveal = $state<'transcript' | 'actions' | null>(null);
	let revealTimer: ReturnType<typeof setTimeout> | null = null;
	let followTimer: ReturnType<typeof setInterval> | null = null;
	let scroller: HTMLElement | null = $state(null);
	let sending = $state(false);
	// Set once this page sent `finish`; the agent's progress snapshot may lag behind its turn.
	let finishedHere = $state(false);
	let editingSpeaker = $state<string | null>(null);
	let speakerDraft = $state('');
	let pollTimer: ReturnType<typeof setTimeout> | null = null;
	let destroyed = false;

	const meeting: MeetingState | null = $derived(read?.state ?? null);
	const threadBusy = $derived(read?.status === 'running');
	const recording = $derived(capture !== null);
	const transcribing = $derived(
		meeting?.status === 'transcribing' ||
			(meeting?.status === 'recording' && !recording && (threadBusy || finishedHere))
	);
	const interrupted = $derived(
		meeting?.status === 'recording' && !recording && !threadBusy && !finishedHere && !recovering
	);
	// While a finish runs: its stage, and how long since the recording was stopped.
	let stoppedAt = $state<number | null>(null);
	let now = $state(Date.now());
	$effect(() => {
		if (!transcribing) return;
		const ticker = setInterval(() => (now = Date.now()), 1000);
		return () => clearInterval(ticker);
	});
	const finishingSince = $derived(
		meeting?.ended_at ? Date.parse(meeting.ended_at) : (stoppedAt ?? null)
	);
	const finishingLabel = $derived(
		meeting?.finishing === 'cleaning'
			? $i18n.t('Cleaning up the transcript and recognising speakers…')
			: $i18n.t('Transcribing…')
	);
	const recoveryActions = $derived(
		interruptedActions({ localParts, liveParts: liveParts(meeting).length })
	);
	const activeAction = $derived<Writing | null>(
		(outputStream && !outputStream.final ? outputStream.kind : null) ??
			meeting?.pending_action ??
			pending?.kind ??
			null
	);
	const prompts = $derived(meeting?.outputs?.prompts ?? []);
	const promptOf = (value: Tab) => prompts.find((output) => output.id === value) ?? null;
	const speakers = $derived(meeting?.transcript?.speakers ?? []);
	const turns = $derived(groupTurns(meeting?.transcript?.segments ?? []));
	const changed = $derived(hasChanges(meeting?.transcript?.segments ?? []));
	const live = $derived(liveParts(meeting));
	const tabHasContent = $derived(
		!composing &&
			(tab === 'transcript'
				? (meeting?.transcript?.segments?.length ?? 0) > 0
				: tab === 'summary'
					? !!meeting?.outputs?.summary
					: !!promptOf(tab)?.markdown)
	);
	const times = $derived(meetingTimes(meeting));
	const fallbackTitle = $derived(
		$i18n.t('Meeting of {{date}}', {
			date: day(times.startedAt ?? undefined).format('LL')
		})
	);
	const title = $derived(titleDraft.trim() || meeting?.title || fallbackTitle);

	$effect(() => {
		// Follow the stored title unless the user is typing or a save is still on its way.
		const stored = meeting?.title ?? '';
		untrack(() => {
			if (!titleFocused && !titleTimer && stored && stored !== titleDraft) {
				titleDraft = stored;
				titleSent = stored;
			}
		});
	});

	const durationLabel = (seconds: number) => {
		const { hours, minutes } = durationParts(seconds);
		if (hours > 0) return $i18n.t('{{hours}} h {{minutes}} min', { hours, minutes });
		if (minutes > 0) return $i18n.t('{{minutes}} min', { minutes });
		return $i18n.t('Less than a minute');
	};

	/** Date, duration and number of speakers, as far as they are known. */
	const subtitle = $derived.by(() => {
		const parts: string[] = [];
		if (times.startedAt) parts.push(day(times.startedAt).format('LL'));
		if (times.durationS !== null) parts.push(durationLabel(times.durationS));
		if (speakers.length) parts.push($i18n.t('{{COUNT}} speakers', { COUNT: speakers.length }));
		return parts;
	});

	const labels = (): ExportLabels => ({
		transcript: $i18n.t('Transcript'),
		summary: $i18n.t('Summary'),
		minutes: $i18n.t('Minutes'),
		actions: $i18n.t('Action items'),
		owner: $i18n.t('Owner'),
		due: $i18n.t('Due'),
		noActions: $i18n.t('No action items'),
		date: $i18n.t('Date'),
		time: $i18n.t('Time'),
		duration: $i18n.t('Duration'),
		speakers: $i18n.t('Speakers')
	});

	const tabLabel = (value: Tab) =>
		value === 'transcript'
			? $i18n.t('Transcript')
			: value === 'summary'
				? $i18n.t('Summary')
				: (promptOf(value)?.name ?? askedName);
	const TABS = $derived<Tab[]>(['summary', 'transcript', ...prompts.map((output) => output.id)]);

	const outputKey = (snapshot: MeetingState | null, kind: Writing) =>
		JSON.stringify(
			(kind === 'prompt' ? snapshot?.outputs?.prompts : snapshot?.outputs?.[kind]) ?? null
		);

	const reducedMotion = () =>
		typeof window !== 'undefined' &&
		window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;

	const startReveal = (kind: 'transcript' | 'actions', count: number) => {
		if (reducedMotion() || count === 0) return;
		const atBottom =
			!!scroller && scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 48;
		reveal = kind;
		if (revealTimer) clearTimeout(revealTimer);
		if (followTimer) clearInterval(followTimer);
		followTimer = atBottom
			? setInterval(
					() => scroller?.scrollTo({ top: scroller.scrollHeight, behavior: 'smooth' }),
					150
				)
			: null;
		revealTimer = setTimeout(
			() => {
				reveal = null;
				if (followTimer) clearInterval(followTimer);
				followTimer = null;
			},
			revealTotalMs(count) + 50
		);
	};

	const revealIn = (kind: 'transcript' | 'actions', index: number, count: number) =>
		reveal === kind
			? {
					y: 6,
					duration: REVEAL_DURATION_MS,
					delay: revealDelays(count)[index] ?? 0,
					easing: cubicOut
				}
			: { duration: 0 };

	const refreshLocalParts = async () => {
		if (meetingId) localParts = (await partStore().parts(meetingId)).length;
	};

	const load = async () => {
		if (!meetingId) return;
		const wasTranscribing = transcribing;
		const actionsBefore = pending?.kind === 'actions' ? pending.before : null;
		try {
			read = await getMeeting(localStorage.token, meetingId);
			if (meeting?.status === 'recording' && !capture) await refreshLocalParts();
			if (wasTranscribing && meeting?.status === 'ready') {
				startReveal('transcript', groupTurns(meeting.transcript?.segments ?? []).length);
			}
			if (actionsBefore !== null && outputKey(meeting, 'actions') !== actionsBefore) {
				startReveal('actions', meeting?.outputs?.actions?.items?.length ?? 0);
			}
		} catch (error) {
			if ((error as { status?: number })?.status === 404) {
				toast.error($i18n.t('This meeting no longer exists.'));
				goto('/meetings');
				return;
			}
			console.error(error);
		} finally {
			loading = false;
		}
		if (pending) {
			if (meeting?.pending_action) {
				pending.seen = true;
			} else {
				const changed = outputKey(meeting, pending.kind) !== pending.before;
				const failed = meeting?.error?.stage === 'action';
				const stale = Date.now() - pending.since > 10 * 60_000;
				if (!threadBusy && (pending.seen || changed || failed || stale)) pending = null;
			}
		}
	};

	const pollDelay = (): number | null => {
		if (recording) return 5000;
		if (sending || pending || activeAction || threadBusy || transcribing) return 2000;
		if (!meeting && meetingId) return 2000;
		return null;
	};

	const schedule = () => {
		if (pollTimer) clearTimeout(pollTimer);
		pollTimer = null;
		const delay = pollDelay();
		if (delay === null || destroyed) return;
		pollTimer = setTimeout(async () => {
			await load();
			schedule();
		}, delay);
	};

	const send = async (input: MeetingInput, { quiet = false } = {}) => {
		if (!meetingId) return false;
		sending = true;
		try {
			await sendWhenIdle(() => sendMeetingInput(localStorage.token, meetingId as string, input));
			return true;
		} catch (error) {
			if (!quiet) toast.error(`${(error as Error)?.message ?? error}`);
			return false;
		} finally {
			sending = false;
			await load();
			schedule();
		}
	};

	const saveTitle = async () => {
		if (titleTimer) clearTimeout(titleTimer);
		titleTimer = null;
		const value = titleDraft.trim();
		if (!meetingId || !value || value === titleSent) return;
		titleSent = value;
		await send({ type: 'set_title', title: value });
	};

	const onTitleInput = () => {
		if (!meetingId) return;
		if (titleTimer) clearTimeout(titleTimer);
		titleTimer = setTimeout(saveTitle, 800);
	};

	const start = async (source: AudioSource, micId: string | null, language: string) => {
		let captured: Capture;
		try {
			// First call in the click: the share picker needs the user gesture.
			captured = await captureAudio(source, micId);
		} catch (error) {
			console.error(error);
			toast.error(
				error instanceof NoAudioTrackError
					? $i18n.t('No audio was shared. Choose a browser tab and turn on "Share tab audio".')
					: $i18n.t('Error accessing media devices.')
			);
			return;
		}
		try {
			const chosen = titleDraft.trim();
			const res = await startMeeting(localStorage.token, {
				type: 'start',
				...(chosen ? { title: chosen } : {}),
				language,
				consent: { text_version: CONSENT_TEXT_VERSION, at: new Date().toISOString() }
			});
			titleSent = chosen;
			meetingId = res.id;
			recorderPart = 1;
			recorderSeq = 1;
			resumedSession = false;
			capture = captured;
			replaceState(`/meetings/${encodeURIComponent(res.id)}`, {});
			await load();
			schedule();
		} catch (error) {
			captured.release();
			toast.error(
				error instanceof MeetingApiError && error.constraint === LANGUAGE_UNSUPPORTED
					? $i18n.t('This meeting language cannot be transcribed. Choose another language.')
					: `${(error as Error)?.message ?? error}`
			);
		}
	};

	const recorded = async () => {
		finishedHere = true;
		stoppedAt = Date.now();
		capture = null;
		await load();
		schedule();
	};

	const discarded = async () => {
		capture = null;
		if (resumedSession) {
			// A discarded resume leaves the meeting as it was: interrupted, still recoverable.
			await load();
			return;
		}
		if (meetingId) {
			const id = meetingId;
			await deleteMeeting(localStorage.token, id).then(
				() => forgetMeeting(id),
				() => {}
			);
		}
		goto('/meetings');
	};

	/** Runs an action on the turn's own stream so the output writes itself into its tab (C6). */
	const runAction = async (kind: OutputKind) => {
		if (kind === 'summary') tab = kind;
		await runOutput(kind, { type: 'action', kind, template_id: null });
	};

	/** Answers the user's own prompt; its answer becomes a tab of its own once written. */
	const runPrompt = async () => {
		const prompt = promptText.trim();
		if (!prompt || activeAction) return;
		const name = promptName.trim() || $i18n.t('Own prompt');
		askedName = name;
		composing = false;
		tab = ASKING;
		const final = await runOutput('prompt', { type: 'prompt', name, prompt });
		const added = (final ?? meeting)?.outputs?.prompts?.at(-1);
		const answered = added?.name === name && added.prompt === prompt;
		if (tab === ASKING) tab = answered && added ? added.id : 'summary';
		// A prompt the agent could not answer stays in the form, so it can be run again.
		if (answered) {
			promptText = '';
			promptName = '';
			await saveSavedPrompts(
				withSavedPrompt(savedPrompts, { name, prompt }, new Date(), crypto.randomUUID())
			);
		} else {
			composing = true;
		}
	};

	// A tab whose answer was removed (here or in another window) falls back to the summary.
	$effect(() => {
		if (tab !== ASKING && !TABS.includes(tab)) untrack(() => (tab = 'summary'));
	});

	const removePrompt = async () => {
		const target = removingPrompt;
		removingPrompt = null;
		if (!target) return;
		if (tab === target.id) tab = 'summary';
		await saveSavedPrompts(withoutSavedPrompt(savedPrompts, target));
		await send({ type: 'remove_prompt', id: target.id });
	};

	// The user's own prompts, kept in their settings so every new meeting answers them.
	const savedPrompts = $derived<SavedPrompt[]>($settings?.meetingPrompts ?? []);
	const saveSavedPrompts = async (next: SavedPrompt[]) => {
		if (JSON.stringify(next) === JSON.stringify(savedPrompts)) return;
		settings.set({ ...$settings, meetingPrompts: next });
		await updateUserSettings(localStorage.token, { ui: $settings }).catch((error) => {
			console.error(error);
			toast.error($i18n.t('Your prompt could not be saved for later meetings.'));
		});
	};

	/** Streams one output turn into the open tab; the final snapshot, or null when the stream dropped. */
	const runOutput = async (kind: Writing, input: MeetingInput): Promise<MeetingState | null> => {
		if (!meetingId) return null;
		const before = outputKey(meeting, kind);
		let stream = startStream(kind);
		outputStream = stream;
		const controller = new AbortController();
		streamAbort = controller;
		try {
			await sendWhenIdle(() =>
				streamMeetingInput(
					localStorage.token,
					meetingId as string,
					input,
					(frame) => {
						stream = reduceStream(stream, frame);
						outputStream = stream;
						if (stream.final && read) {
							read = { ...read, state: stream.final };
							if (kind === 'actions' && outputKey(stream.final, 'actions') !== before) {
								startReveal('actions', stream.final.outputs?.actions?.items?.length ?? 0);
							}
						}
					},
					controller.signal
				)
			);
		} catch (error) {
			if (controller.signal.aborted) return null;
			if (error instanceof MeetingApiError) {
				toast.error(error.message);
				outputStream = null;
				return null;
			}
			console.error('Output stream dropped', error);
		} finally {
			if (streamAbort === controller) streamAbort = null;
		}
		if (!stream.final) {
			// The stream dropped before the result: the turn runs on, so poll for it as before.
			pending = { kind, before, since: Date.now(), seen: false };
		}
		const final = stream.final;
		outputStream = null;
		await load();
		schedule();
		return final;
	};

	const saveSpeaker = async (label: string) => {
		const name = speakerDraft.trim();
		editingSpeaker = null;
		if (!name || name === speakerName(speakers, label)) return;
		await send({ type: 'rename_speaker', label, name });
	};

	/** Continue an interrupted meeting as a new part; its consent stands. */
	const resume = async (source: AudioSource, micId: string | null) => {
		let captured: Capture;
		try {
			captured = await captureAudio(source, micId);
		} catch (error) {
			console.error(error);
			toast.error(
				error instanceof NoAudioTrackError
					? $i18n.t('No audio was shared. Choose a browser tab and turn on "Share tab audio".')
					: $i18n.t('Error accessing media devices.')
			);
			return;
		}
		recorderPart = nextPart(await partStore().parts(meetingId as string));
		recorderSeq = nextChunkSeq(meeting?.live);
		resuming = false;
		resumedSession = true;
		capture = captured;
	};

	/** Finish from the parts on this device, or with none: then only the live transcript is used. */
	const finishInterrupted = async (useLocalParts: boolean) => {
		if (!meetingId) return;
		recovering = true;
		try {
			const parts = useLocalParts ? await partStore().parts(meetingId) : [];
			await finishMeeting(
				localStorage.token,
				meetingId,
				parts.map(({ blob }) => blob)
			);
			finishedHere = true;
			stoppedAt = Date.now();
		} catch (error) {
			toast.error(`${(error as Error)?.message ?? error}`);
		} finally {
			recovering = false;
			await load();
			schedule();
		}
	};

	/** A new chat with this meeting attached, through the draft the new chat restores. */
	const chatAbout = () => {
		if (!meetingId) return;
		const item = {
			type: 'meeting' as const,
			id: meetingId,
			name: title,
			status: 'processed' as const
		};
		try {
			sessionStorage.setItem(
				'chat-input',
				draftWithMeeting(sessionStorage.getItem('chat-input'), item)
			);
		} catch (error) {
			console.error(error);
		}
		goto('/');
	};

	const remove = async () => {
		if (!meetingId) return;
		try {
			await deleteMeeting(localStorage.token, meetingId);
			forgetMeeting(meetingId);
			await partStore().remove(meetingId);
			toast.success($i18n.t('Meeting deleted'));
			goto('/meetings');
		} catch (error) {
			toast.error(`${(error as Error)?.message ?? error}`);
		}
	};

	const meta = (): MeetingMeta => ({
		title,
		date: times.startedAt ? day(times.startedAt).format('LL') : null,
		time: times.startedAt
			? `${day(times.startedAt).format('LT')}${times.endedAt ? `–${day(times.endedAt).format('LT')}` : ''}`
			: null,
		duration: times.durationS !== null ? formatTimestamp(times.durationS) : null,
		speakers: speakerNames(meeting)
	});

	const exportMarkdown = (): string | null => {
		if (!meeting) return null;
		if (tab === 'transcript') return transcriptMarkdown(meta(), meeting, labels());
		const answer = promptOf(tab);
		if (answer) {
			const body = `${metadataMarkdown(meta(), labels())}## ${answer.name}\n\n${answer.markdown.trim()}\n`;
			return withSpeakerNames(body, speakers);
		}
		const summary = outputMarkdown(meta(), meeting, 'summary', labels());
		return summary === null ? null : withSpeakerNames(summary, speakers);
	};

	/** The open tab's own text, without the export header; summary labels carry the given names. */
	const copyTab = async () => {
		const text =
			tab === 'transcript'
				? transcriptText(meeting)
				: withSpeakerNames(
						(promptOf(tab)?.markdown ?? meeting?.outputs?.summary?.markdown) || '',
						speakers
					);
		if (!text.trim()) {
			toast.error($i18n.t('Not generated yet.'));
			return;
		}
		if (await copyToClipboard(text)) toast.success($i18n.t('Copied to clipboard'));
		else toast.error($i18n.t('Copying failed'));
	};

	const saveAs = (blob: Blob, name: string) => {
		const url = URL.createObjectURL(blob);
		const link = Object.assign(document.createElement('a'), { href: url, download: name });
		document.body.append(link);
		link.click();
		link.remove();
		setTimeout(() => URL.revokeObjectURL(url), 1000);
	};

	const download = async (format: 'md' | 'docx' | 'pdf') => {
		const markdown = exportMarkdown();
		if (!markdown) {
			toast.error($i18n.t('Not generated yet.'));
			return;
		}
		const name = `${fileStem(title)}-${fileStem(tabLabel(tab))}`;
		try {
			if (format === 'md') {
				saveAs(new Blob([markdown], { type: 'text/markdown;charset=utf-8' }), `${name}.md`);
			} else if (format === 'docx') {
				saveAs(await markdownToDocx(markdown), `${name}.docx`);
			} else {
				await printDocument(name, markdown, 'markdown');
			}
		} catch (error) {
			console.error(error);
			toast.error($i18n.t('Download failed'));
		}
	};

	beforeNavigate(({ cancel, type }) => {
		if (recording && type !== 'leave' && !confirm($i18n.t('Stop this recording and leave?')))
			cancel();
	});

	onMount(async () => {
		if (meetingId) {
			await load();
			schedule();
		}
	});

	onDestroy(() => {
		destroyed = true;
		if (pollTimer) clearTimeout(pollTimer);
		streamAbort?.abort();
		if (revealTimer) clearTimeout(revealTimer);
		if (followTimer) clearInterval(followTimer);
		if (titleTimer) saveTitle();
	});

	$effect(() => {
		// Re-arm polling whenever the snapshot or local activity changes what we wait for.
		void [read, pending, sending, capture];
		tick().then(schedule);
	});

	// The agent suggests a title for a meeting started without one. soev-api takes a meeting's list
	// title from inputs only, so the page confirms it with `set_title`, once; that clears the marker.
	let titleConfirmed = false;
	$effect(() => {
		const suggested = meeting?.title_suggested ? meeting.title : null;
		if (meeting?.status !== 'ready' || !suggested || titleConfirmed || sending || threadBusy)
			return;
		titleConfirmed = true;
		untrack(() => {
			titleSent = suggested;
			send({ type: 'set_title', title: suggested }, { quiet: true });
		});
	});

	// The summary is written once the transcript is ready, without asking; only once per visit, so a
	// failed attempt leaves the button below instead of retrying in a loop.
	let summaryRequested = false;
	let summarySettled = $state(false);
	$effect(() => {
		if (meeting?.status !== 'ready' || meeting.outputs?.summary || summaryRequested) return;
		if ((meeting.transcript?.segments?.length ?? 0) === 0) return;
		if (activeAction || sending || threadBusy || pending) return;
		summaryRequested = true;
		untrack(() => runAction('summary').finally(() => (summarySettled = true)));
	});

	// Then the user's saved prompts, one at a time, for a meeting that ended after they were saved.
	// Each is tried once per visit, so one the agent cannot answer is not retried in a loop.
	const promptsTried = new Set<string>();
	$effect(() => {
		if (meeting?.status !== 'ready' || (meeting.transcript?.segments?.length ?? 0) === 0) return;
		if (!meeting.outputs?.summary && !summarySettled) return;
		if (activeAction || sending || threadBusy || pending) return;
		const next = promptsToRun(savedPrompts, meeting).find((entry) => !promptsTried.has(entry.id));
		if (!next) return;
		promptsTried.add(next.id);
		untrack(() => runOutput('prompt', { type: 'prompt', name: next.name, prompt: next.prompt }));
	});

	// Arrow keys move between the tabs, as in any tab list.
	const onTabKey = (event: KeyboardEvent) => {
		if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
		event.preventDefault();
		const index = TABS.indexOf(tab);
		tab = TABS[(index + (event.key === 'ArrowRight' ? 1 : TABS.length - 1)) % TABS.length];
		tick().then(() => document.getElementById(`meeting-tab-${tab}`)?.focus());
	};

	const tabClass = (selected: boolean) =>
		`-mb-px border-b-2 px-1 pb-2 pt-1 text-sm font-medium transition outline-hidden focus-visible:text-gray-900 dark:focus-visible:text-white ${selected ? 'border-sky-500 text-gray-900 dark:border-sky-400 dark:text-gray-100' : 'border-transparent text-gray-500 hover:text-gray-800 dark:hover:text-gray-200'}`;
	const secondaryButton =
		'flex items-center gap-1.5 rounded-full border border-gray-100 px-3.5 py-1.5 text-sm text-gray-900 transition hover:bg-gray-50 dark:border-gray-850 dark:text-gray-100 dark:hover:bg-gray-850 disabled:opacity-50 disabled:cursor-not-allowed';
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

<ConfirmDialog
	bind:show={showRemovePrompt}
	title={$i18n.t('Remove this tab?')}
	message={$i18n.t(
		'The answer to "{{name}}" is deleted from this meeting, and the prompt no longer runs for new meetings.',
		{ name: removingPrompt?.name ?? '' }
	)}
	confirmLabel={$i18n.t('Remove')}
	onConfirm={removePrompt}
/>

{#snippet promptForm()}
	<form
		class="flex max-w-2xl flex-col gap-4"
		onsubmit={(event) => {
			event.preventDefault();
			runPrompt();
		}}
	>
		<label class="block">
			<span class="mb-2 block text-sm font-medium text-gray-800 dark:text-gray-200">
				{$i18n.t('Your prompt')}
			</span>
			<!-- svelte-ignore a11y_autofocus -->
			<textarea
				class="w-full resize-y rounded-lg bg-gray-50 px-4 py-2 text-sm outline-hidden dark:bg-gray-850 dark:text-gray-300"
				rows="4"
				maxlength={PROMPT_LIMITS.prompt}
				autofocus
				bind:value={promptText}
				placeholder={$i18n.t('E.g. Write an email to the client with the agreements we made')}
			></textarea>
		</label>
		<label class="block">
			<span class="mb-2 block text-sm font-medium text-gray-800 dark:text-gray-200">
				{$i18n.t('Tab name')}
			</span>
			<input
				class="w-full rounded-lg bg-gray-50 px-4 py-2 text-sm outline-hidden dark:bg-gray-850 dark:text-gray-300"
				type="text"
				maxlength={PROMPT_LIMITS.name}
				bind:value={promptName}
				placeholder={$i18n.t('E.g. Email to client')}
			/>
		</label>
		<div class="flex flex-wrap items-center gap-2">
			<button
				type="submit"
				class="rounded-full px-4 py-2 text-sm font-medium transition disabled:cursor-not-allowed disabled:opacity-50 {ACCENT}"
				disabled={!promptText.trim() || !!activeAction || sending || threadBusy}
			>
				{$i18n.t('Run')}
			</button>
			<button
				type="button"
				class="rounded-full px-4 py-2 text-sm text-gray-700 transition hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-gray-850"
				onclick={() => (composing = false)}
			>
				{$i18n.t('Cancel')}
			</button>
		</div>
		<div class="text-xs text-gray-500">
			{$i18n.t(
				'The answer is written from the transcript. The prompt is saved and runs by itself for your next meetings.'
			)}
		</div>
	</form>
{/snippet}

{#snippet liveTranscript(recordingNow: boolean)}
	<!-- The list stays mounted so only paragraphs that arrive later fade in (local transitions). -->
	{#if recordingNow || live.length > 0}
		<section
			class="mt-8 rounded-2xl border border-gray-100 p-5 dark:border-gray-850"
			aria-label={$i18n.t('What we hear so far')}
		>
			<div class="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
				<h2 class="text-sm font-medium text-gray-900 dark:text-gray-100">
					{$i18n.t('What we hear so far')}
				</h2>
				{#if recordingNow}
					<span class="text-xs text-gray-500">
						{$i18n.t('The text runs about half a minute behind')}
					</span>
				{/if}
			</div>
			<div class="mt-3 space-y-3" aria-live="polite">
				{#each live as part, index (index)}
					<p
						class="text-sm leading-relaxed text-gray-700 dark:text-gray-300"
						in:fly={reducedMotion()
							? { duration: 0 }
							: { y: 6, duration: REVEAL_DURATION_MS, easing: cubicOut }}
					>
						{part}
					</p>
				{:else}
					<p class="text-sm text-gray-500">
						{$i18n.t('The first part appears after about half a minute.')}
					</p>
				{/each}
			</div>
		</section>
	{/if}
{/snippet}

{#snippet diffText(ops: DiffOp[])}
	{#each ops as op, index (index)}{#if index > 0 && !attachesLeft(op.text)}{' '}{/if}{#if op.type === 'same'}{op.text}{:else if op.type === 'removed'}<del
				class="text-gray-400 dark:text-gray-500 decoration-gray-400/70 {op.punctuation
					? 'opacity-60'
					: ''}">{op.text}</del
			>{:else}<ins
				class="no-underline rounded-sm bg-gray-100 px-0.5 dark:bg-gray-800 {op.punctuation
					? 'opacity-60'
					: ''}">{op.text}</ins
			>{/if}{/each}
{/snippet}

{#snippet backLink()}
	<a
		href="/meetings"
		class="inline-flex items-center gap-1.5 rounded text-sm text-gray-500 transition hover:text-gray-900 dark:hover:text-gray-100"
	>
		<ArrowLeft className="size-3.5" strokeWidth="2" />
		{$i18n.t('Meetings')}
	</a>
{/snippet}

<div
	class="flex flex-col w-full h-screen max-h-[100dvh] transition-width duration-200 ease-in-out {$showSidebar
		? 'md:max-w-[calc(100%-var(--sidebar-width))]'
		: ''} max-w-full"
>
	<div bind:this={scroller} class="relative flex-1 w-full max-h-full overflow-y-auto pt-2">
		{#if $mobile}
			<div class="px-2.5">
				<Tooltip content={$showSidebar ? $i18n.t('Close Sidebar') : $i18n.t('Open Sidebar')}>
					<button
						class="cursor-pointer flex rounded-lg hover:bg-gray-100 dark:hover:bg-gray-850 transition"
						aria-label={$showSidebar ? $i18n.t('Close Sidebar') : $i18n.t('Open Sidebar')}
						type="button"
						onclick={() => showSidebar.set(!$showSidebar)}
					>
						<div class="self-center p-1.5">
							<SidebarIcon className="size-4" />
						</div>
					</button>
				</Tooltip>
			</div>
		{/if}

		<div class="mx-auto w-full max-w-5xl px-4 pt-4 pb-10 md:pt-8">
			{#if !meetingId}
				{@render backLink()}
				<div class="mt-6">
					<ConsentForm
						{source}
						bind:title={titleDraft}
						onStart={start}
						onCancel={() => goto('/meetings')}
					/>
				</div>
			{:else if capture}
				<div class="pt-4">
					<MeetingRecorder
						{meetingId}
						{capture}
						{title}
						part={recorderPart}
						firstSeq={recorderSeq}
						onFinished={recorded}
						onDiscard={discarded}
					/>
				</div>
				{@render liveTranscript(true)}
			{:else}
				{@render backLink()}

				<div class="mt-4 flex flex-wrap items-start justify-between gap-3">
					<div class="min-w-0 flex-1">
						<input
							class="-mx-1.5 w-full rounded-lg bg-transparent px-1.5 text-2xl font-medium text-gray-900 outline-hidden transition hover:bg-gray-50 focus:bg-gray-50 dark:text-gray-100 dark:hover:bg-gray-850 dark:focus:bg-gray-850"
							type="text"
							maxlength="200"
							aria-label={$i18n.t('Title')}
							title={$i18n.t('Click to rename')}
							placeholder={fallbackTitle}
							bind:value={titleDraft}
							oninput={onTitleInput}
							onfocus={() => (titleFocused = true)}
							onblur={() => {
								titleFocused = false;
								saveTitle();
							}}
							onkeydown={(event) => {
								if (event.key === 'Enter') (event.currentTarget as HTMLInputElement).blur();
							}}
						/>
						{#if subtitle.length}
							<div class="mt-1 text-sm text-gray-500">{subtitle.join(' · ')}</div>
						{/if}
					</div>

					<div class="flex shrink-0 items-center gap-2">
						{#if meeting?.status === 'ready' && tabHasContent && activeAction !== tab}
							<button type="button" class={secondaryButton} onclick={copyTab}>
								<Clipboard className="size-3.5" />
								{$i18n.t('Copy text')}
							</button>
							<DownloadButton className={secondaryButton} onDownload={download} />
						{/if}
						<MeetingMenu
							bind:show={showMenu}
							onChat={meeting?.status === 'ready' ? chatAbout : null}
							onDelete={() => (showDelete = true)}
						>
							<button
								class="flex size-8 items-center justify-center rounded-full text-gray-500 transition hover:bg-gray-100 hover:text-gray-900 dark:hover:bg-gray-850 dark:hover:text-gray-100"
								type="button"
								aria-label={$i18n.t('Meeting menu')}
							>
								<EllipsisHorizontal className="size-4" />
							</button>
						</MeetingMenu>
					</div>
				</div>

				<div class="mt-6">
					{#if loading}
						<div class="flex justify-center py-10"><Spinner className="size-4" /></div>
					{:else if resuming}
						<ConsentForm resume onStart={resume} onCancel={() => (resuming = false)} />
					{:else}
						{#if meeting?.error && !transcribing}
							<div
								class="mb-4 flex items-center gap-2 rounded-xl bg-gray-50 px-4 py-3 text-sm text-gray-700 dark:bg-gray-850 dark:text-gray-300"
								role="alert"
							>
								<div class="flex-1">{meeting.error.message}</div>
								{#if meeting.error.retryable}
									<button
										type="button"
										class={secondaryButton}
										disabled={sending || threadBusy}
										onclick={() => send({ type: 'retry' })}
									>
										{$i18n.t('Try again')}
									</button>
								{/if}
							</div>
						{/if}

						{#if recovering}
							<div class="flex items-center gap-2 text-sm text-gray-500">
								<Spinner className="size-3.5" />
								{$i18n.t('Uploading recording…')}
							</div>
							{@render liveTranscript(false)}
						{:else if interrupted}
							<div class="text-sm text-gray-800 dark:text-gray-200">
								{$i18n.t('This recording was interrupted.')}
							</div>
							<div class="mt-3 flex flex-wrap items-center gap-2">
								{#if recoveryActions.includes('finish_local')}
									<button
										type="button"
										class={secondaryButton}
										onclick={() => finishInterrupted(true)}
									>
										{$i18n.t('Finish recording')}
									</button>
								{/if}
								<button type="button" class={secondaryButton} onclick={() => (resuming = true)}>
									{$i18n.t('Continue recording')}
								</button>
								{#if recoveryActions.includes('finish_live')}
									<button
										type="button"
										class={secondaryButton}
										onclick={() => finishInterrupted(false)}
									>
										{$i18n.t('Finish with the live transcript')}
									</button>
								{/if}
							</div>
							<div class="mt-2 text-xs leading-5 text-gray-500">
								{#if recoveryActions.includes('finish_local')}
									{$i18n.t('The recording is still on this device and can be finished from here.')}
								{/if}
								{#if recoveryActions.includes('finish_live')}
									{$i18n.t(
										'Finishing with the live transcript uses the rough text only, without speakers.'
									)}
								{/if}
							</div>
							{@render liveTranscript(false)}
						{:else if !meeting || transcribing}
							<div class="flex items-center gap-2 text-sm text-gray-500">
								<Spinner className="size-3.5" />
								<span class="text-gray-700 dark:text-gray-300">{finishingLabel}</span>
								{#if finishingSince !== null}
									<span class="tabular-nums">
										{formatTimestamp(Math.max(0, (now - finishingSince) / 1000))}
									</span>
								{/if}
							</div>
							{@render liveTranscript(false)}
						{:else if meeting.status === 'ready'}
							<div class="flex flex-col gap-8 lg:flex-row lg:items-start">
								<div class="min-w-0 flex-1">
									<div
										class="flex items-end justify-between gap-3 border-b border-gray-100 dark:border-gray-850"
									>
										<div class="flex min-w-0 items-end gap-5 overflow-x-auto scrollbar-none">
											<div class="flex gap-5" role="tablist" aria-label={$i18n.t('Report')}>
												{#each TABS as value (value)}
													<button
														type="button"
														role="tab"
														id="meeting-tab-{value}"
														aria-selected={!composing && tab === value}
														aria-controls="meeting-panel"
														tabindex={tab === value ? 0 : -1}
														class="{tabClass(
															!composing && tab === value
														)} max-w-48 shrink-0 truncate"
														onclick={() => {
															tab = value;
															composing = false;
														}}
														onkeydown={onTabKey}
													>
														{tabLabel(value)}
													</button>
												{/each}
											</div>
											{#if tab === ASKING && !composing}
												<span class="{tabClass(true)} max-w-48 shrink-0 truncate">{askedName}</span>
											{/if}
											<button
												type="button"
												class="-mb-px flex shrink-0 items-center gap-1.5 border-b-2 px-1 pt-1 pb-2 text-sm transition outline-hidden disabled:cursor-not-allowed disabled:opacity-50 {composing
													? 'border-sky-500 text-gray-900 dark:border-sky-400 dark:text-gray-100'
													: 'border-transparent text-gray-500 hover:text-gray-800 dark:hover:text-gray-200'}"
												aria-label={$i18n.t('Add own prompt')}
												aria-expanded={composing}
												aria-controls="meeting-panel"
												disabled={prompts.length >= PROMPT_LIMITS.outputs ||
													activeAction === 'prompt'}
												title={prompts.length >= PROMPT_LIMITS.outputs
													? $i18n.t(
															'A meeting keeps at most {{count}} own prompts. Remove one first.',
															{
																count: PROMPT_LIMITS.outputs
															}
														)
													: $i18n.t('Add own prompt')}
												onclick={() => (composing = true)}
											>
												<Plus className="size-3.5" strokeWidth="2" />
												{$i18n.t('Add')}
											</button>
											{#if activeAction === 'prompt' && tab !== ASKING}
												<span class="flex shrink-0 items-center gap-1.5 pb-2 text-xs text-gray-500">
													<Spinner className="size-3" />
													{$i18n.t('Running your prompts…')}
												</span>
											{/if}
										</div>

										{#if tab === 'transcript' && changed}
											<label
												class="mb-2 flex cursor-pointer items-center gap-1.5 text-xs text-gray-500"
											>
												<input type="checkbox" bind:checked={showChanges} />
												{$i18n.t('Show changes')}
											</label>
										{/if}
									</div>

									<div
										id="meeting-panel"
										class="pt-5"
										role="tabpanel"
										aria-labelledby="meeting-tab-{tab}"
									>
										{#if composing}
											{@render promptForm()}
										{:else if tab === 'summary'}
											{@const output = meeting.outputs?.summary}
											{#if outputStream && outputStream.kind === 'summary' && !outputStream.final && outputStream.text}
												<div class="markdown-prose">
													<Markdown
														id={`meeting-${meetingId}-summary-stream`}
														content={withSpeakerNames(outputStream.text, speakers)}
														done={false}
													/>
												</div>
											{:else if activeAction === 'summary'}
												<div class="mb-3 text-sm text-gray-500">
													{$i18n.t('Writing the summary…')}
												</div>
												<Skeleton />
											{:else if !output && turns.length === 0}
												<!-- Nothing to summarise: a summary of silence is made up. -->
												<div class="py-12 text-center text-sm text-gray-500">
													{$i18n.t('No speech was recognised.')}
												</div>
											{:else if !output}
												<div class="py-12 text-center">
													<div class="text-sm text-gray-900 dark:text-gray-100">
														{$i18n.t('There is no summary yet.')}
													</div>
													<button
														type="button"
														class="mx-auto mt-4 {secondaryButton}"
														disabled={sending || threadBusy}
														onclick={() => runAction('summary')}
													>
														{$i18n.t('Write summary')}
													</button>
												</div>
											{:else}
												<div class="markdown-prose">
													<Markdown
														id={`meeting-${meetingId}-summary`}
														content={withSpeakerNames(output.markdown ?? '', speakers)}
													/>
												</div>
											{/if}
										{:else if tab === 'transcript'}
											<div class="space-y-5">
												{#each turns as turn, index (index)}
													<div in:fly|global={revealIn('transcript', index, turns.length)}>
														<div class="mb-1 flex items-baseline gap-3 text-sm">
															<span class="tabular-nums text-xs text-gray-500"
																>{formatTimestamp(turn.start)}</span
															>
															<span class="font-medium text-gray-900 dark:text-gray-100"
																>{speakerName(speakers, turn.speaker)}</span
															>
														</div>
														<div class="text-sm leading-relaxed text-gray-800 dark:text-gray-200">
															{#if showChanges && changed}
																{@render diffText(
																	turn.segments.flatMap((segment) =>
																		wordDiff(segment.raw, segment.clean || segment.raw)
																	)
																)}
															{:else}
																{turn.texts.join(' ')}
															{/if}
														</div>
													</div>
												{:else}
													<div class="text-sm text-gray-500">
														{$i18n.t('No speech was recognised.')}
													</div>
												{/each}
											</div>
										{:else if tab === ASKING}
											{#if outputStream?.kind === 'prompt' && !outputStream.final && outputStream.text}
												<div class="markdown-prose">
													<Markdown
														id={`meeting-${meetingId}-prompt-stream`}
														content={withSpeakerNames(outputStream.text, speakers)}
														done={false}
													/>
												</div>
											{:else}
												<div class="mb-3 text-sm text-gray-500">
													{$i18n.t('Working on your prompt…')}
												</div>
												<Skeleton />
											{/if}
										{:else}
											{@const answer = promptOf(tab)}
											{#if answer}
												<div class="mb-4 flex items-start justify-between gap-3">
													<div class="min-w-0 text-xs leading-5 text-gray-500">
														<span class="font-medium">{$i18n.t('Your prompt')}:</span>
														{answer.prompt}
													</div>
													<button
														type="button"
														class="shrink-0 rounded text-xs text-gray-500 underline underline-offset-2 transition hover:text-gray-900 disabled:opacity-50 dark:hover:text-gray-100"
														disabled={sending || threadBusy}
														onclick={() => {
															removingPrompt = answer;
															showRemovePrompt = true;
														}}
													>
														{$i18n.t('Remove tab')}
													</button>
												</div>
												<div class="markdown-prose">
													<Markdown
														id={`meeting-${meetingId}-${answer.id}`}
														content={withSpeakerNames(answer.markdown, speakers)}
													/>
												</div>
											{/if}
										{/if}
									</div>
								</div>

								{#if speakers.length}
									<aside
										class="w-full shrink-0 rounded-2xl border border-gray-100 p-5 lg:w-72 dark:border-gray-850"
										aria-label={$i18n.t('Speakers')}
									>
										<h2 class="text-sm font-medium text-gray-900 dark:text-gray-100">
											{$i18n.t('Speakers')}
										</h2>
										<ul class="mt-3 flex flex-col gap-1">
											{#each speakers as speaker (speaker.label)}
												<li class="flex min-h-9 items-center justify-between gap-2">
													{#if editingSpeaker === speaker.label}
														<!-- svelte-ignore a11y_autofocus -->
														<input
															class="w-full rounded-lg bg-gray-50 px-3 py-1.5 text-sm outline-hidden dark:bg-gray-850"
															aria-label={$i18n.t('Name of {{speaker}}', {
																speaker: speaker.label
															})}
															placeholder={speaker.label}
															autofocus
															bind:value={speakerDraft}
															onkeydown={(event) => {
																if (event.key === 'Enter') saveSpeaker(speaker.label);
																if (event.key === 'Escape') editingSpeaker = null;
															}}
															onblur={() => saveSpeaker(speaker.label)}
														/>
													{:else}
														<span class="min-w-0 truncate text-sm text-gray-800 dark:text-gray-200">
															{speaker.name || speaker.label}
															{#if speaker.name}
																<span class="text-xs text-gray-500">({speaker.label})</span>
															{/if}
														</span>
														<button
															type="button"
															class="shrink-0 rounded text-sm text-gray-700 underline underline-offset-2 transition hover:text-gray-900 disabled:opacity-50 dark:text-gray-300 dark:hover:text-white"
															disabled={sending || threadBusy}
															onclick={() => {
																speakerDraft = speaker.name ?? '';
																editingSpeaker = speaker.label;
															}}
														>
															{speaker.name ? $i18n.t('Change') : $i18n.t('Give a name')}
														</button>
													{/if}
												</li>
											{/each}
										</ul>
									</aside>
								{/if}
							</div>
						{:else if meeting.status === 'failed' && !meeting.error}
							<div class="text-sm text-gray-500">
								{$i18n.t('This meeting could not be transcribed.')}
							</div>
							{@render liveTranscript(false)}
						{:else if meeting.status === 'failed'}
							{@render liveTranscript(false)}
						{/if}
					{/if}
				</div>
			{/if}
		</div>
	</div>
</div>
