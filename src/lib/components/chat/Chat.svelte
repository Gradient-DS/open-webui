<script lang="ts">
	import { turnErrorDetails } from '$lib/utils/turnError';
	import {
		composerPreferences,
		composerUserDefaults, // [Gradient] Per-chat selections never seed new chats.
		composerFeatures,
		composerFromFeatures,
		type ComposerPreferences
	} from '$lib/utils/composerPreferences';
	import type { LiveToolState } from '$lib/utils/toolState';
	import {
		grantedLiveState,
		liveConnected,
		liveDefaultState,
		liveGranted,
		liveGrants,
		prefetchLiveFamilies,
		type LiveFamily
	} from '$lib/utils/live-connections';
	import { getHistorySide } from '$lib/utils/dataSeparation';
	import { turnNotices, withoutRemoved } from '$lib/utils/turnNotices';
	import type { ChatAttachment } from '$lib/types/chatAttachment';
	import {
		applyFileStatus,
		applyUploadResult,
		isAwaitingUpload,
		isPending
	} from '$lib/utils/messageQueue';
	import { expectSettled, markSettled, turnAnswered } from '$lib/utils/turnSettled';
	import { extractDocumentsFromMessage } from '$lib/utils/agentDocument';
	import { v4 as uuidv4 } from 'uuid';
	import { toast } from 'svelte-sonner';
	import { hasFeatureAccess, isFeatureEnabled, sandboxAvailable } from '$lib/utils/features';
	import { deliveredFileName, isDeliveredFile } from '$lib/utils/deliveredFile';

	import { getContext, onDestroy, onMount, setContext, tick } from 'svelte';
	import { fade } from 'svelte/transition';
	const i18n: Writable<i18nType> = getContext('i18n');

	import { goto } from '$app/navigation';
	import { page } from '$app/stores';

	import { get, type Writable } from 'svelte/store';
	import type { i18n as i18nType } from 'i18next';
	import { WEBUI_BASE_URL } from '$lib/constants';
	import equal from 'fast-deep-equal';

	import {
		chatId,
		config,
		type Model,
		models as rawModels,
		tags as allTags,
		settings,
		showSidebar,
		WEBUI_NAME,
		user,
		socket,
		audioQueue,
		showControls,
		showCallOverlay,
		temporaryChatEnabled,
		mobile,
		chatTitle,
		showArtifacts,
		artifactContents,
		showDocument,
		documentContents,
		openDocumentTabSignal,
		requestedWorkspaceFile,
		tools,
		toolServers,
		terminalServers,
		functions,
		selectedFolder,
		showEmbeds,
		selectedTerminalId,
		showFileNavPath,
		showFileNavDir,
		chatRequestQueues,
		submitPromptSignal,
		desktopEvent
	} from '$lib/stores';
	// [Gradient] Keep assistant composition and selection migration outside the chat lifecycle.
	import {
		effectiveModels as models,
		activeAssistant,
		activeAssistantId,
		assistantDefaultModelBlocked,
		reconcileAssistantSelection,
		reconcileFolderSelection,
		llmSelection
	} from '$lib/stores/assistant';
	import { selectAssistant } from '$lib/utils/assistantSelection';
	import { assistantDefaultLLMId, isLLM, pickableLLMs, urlChoosesLLM } from '$lib/utils/assistants';
	import {
		refreshChatList,
		refreshFolderChatLists,
		markConversationRead
	} from '$lib/stores/chatList';

	import {
		convertMessagesToHistory,
		copyToClipboard,
		getMessageContentParts,
		createMessagesList,
		sanitizeHistory,
		getPromptVariables,
		processDetails,
		removeAllDetails,
		getCodeBlockContents,
		temporaryChatId,
		displayFileHandler,
		getUsageTokenCount
	} from '$lib/utils';
	import { AudioQueue } from '$lib/utils/audio';
	import { isTemporaryChatId } from '$lib/utils/chatId';
	import { applyResponseStreamEvent, getOutputText } from './Messages/structuredOutput';

	import {
		archiveChatById,
		compactChatById,
		createNewChat,
		deleteChatById,
		forkChatById,
		getAllTags,
		getChatById,
		getTagsById,
		resolveChatMessageToolCall,
		updateChatById,
		updateChatFolderIdById
	} from '$lib/apis/chats';
	import { generateOpenAIChatCompletion } from '$lib/apis/chat';
	import { generateThreadCompletion } from '$lib/apis/threadCompletion';
	import { answerQuestion, AnswerRefused } from '$lib/apis/questions'; // [Claude] GRA-892
	import {
		TOOL_QUESTION,
		coveredAhead,
		takeCovered,
		waitingQuestion,
		type AnswerOutcome,
		type AnswerToolQuestion,
		type ToolQuestion
	} from '$lib/utils/toolQuestions';
	import { updateThreadReasoning, retainReasoningTiming } from '$lib/utils/threadReasoning';
	import { threadAPI } from '$lib/apis/threads';
	import { threadEditInput, threadRegenerationInput } from '$lib/utils/threadRegeneration';
	import { canRegenerateResponse } from '$lib/utils/features';
	import { buildThreadHistory, extendProjectionToTurn, mergeProjection } from '$lib/utils/threads';
	import type { ProjectionPage, ThreadVersion, VersionKind } from '$lib/apis/threads';
	import { processUrl } from '$lib/apis/retrieval';
	import { getAndUpdateUserLocation, getUserInfoById, updateUserSettings } from '$lib/apis/users';
	import {
		chatAction,
		generateMoACompletion,
		stopTasksByChatId,
		getTaskIdsByChatId
	} from '$lib/apis';
	import { getTools } from '$lib/apis/tools';
	import { uploadFile } from '$lib/apis/files';
	import { createOpenAITextStream } from '$lib/apis/streaming';
	import { getFunctions } from '$lib/apis/functions';
	import { initiateOAuthRedirect } from '$lib/apis/configs';
	import { updateFolderById } from '$lib/apis/folders';
	import { isAgentRouted } from '$lib/utils/features';
	import { routeWebAttachment } from '$lib/utils/webAttachments';

	import Banner from '../common/Banner.svelte';
	import MessageInput from '$lib/components/chat/MessageInput.svelte';
	import Messages from '$lib/components/chat/Messages.svelte';
	import Navbar from '$lib/components/chat/Navbar.svelte';
	import ChatControls from './ChatControls.svelte';
	import { CHAT_FILE_PANEL, type OpenFileInPanel } from './Messages/Citations/fileCitation'; // [Gradient]
	import { openFileInPanel } from '$lib/stores/citations'; // [Gradient]
	import EventConfirmDialog from '../common/ConfirmDialog.svelte';
	import DeleteConfirmDialog from '../common/ConfirmDialog.svelte';
	import WebSearchConfirmDialog from '../common/ConfirmDialog.svelte';
	import Placeholder from './Placeholder.svelte';
	import FilesOverlay from './MessageInput/FilesOverlay.svelte';
	import NotificationToast from '../NotificationToast.svelte';
	import Spinner from '../common/Spinner.svelte';
	import Modal from '../common/Modal.svelte';
	import { isEmbedWindow } from '../common/FullHeightIframe.svelte';
	import Tooltip from '../common/Tooltip.svelte';
	import Sidebar from '../icons/Sidebar.svelte';
	import Image from '../common/Image.svelte';

	import ConversationFeedback from '$lib/components/chat/ConversationFeedback.svelte';
	import FeedbackButton from './FeedbackButton.svelte';
	import XMark from '../icons/XMark.svelte';
	import EmbeddedChatHistoryDropdown from './EmbeddedChatHistoryDropdown.svelte';
	import InputVariablesModal from './MessageInput/InputVariablesModal.svelte';

	export let chatIdProp = '';
	export let embedded = false;
	export let embeddedTitle = '';
	export let embeddedChats = [];
	export let embeddedDraftKey = '';
	export let suggestedPrompts = [];
	export let selectedText = '';
	export let onInsertToNote: ((content: string) => void) | null = null;
	export let onCloseEmbedded: (() => void) | null = null;
	export let onNewEmbeddedChat: (() => void | Promise<void>) | null = null;
	export let onCreateEmbeddedChat: (() => any | Promise<any>) | null = null;
	export let onSelectEmbeddedChat: ((chatId: string) => void | Promise<void>) | null = null;
	export let onDeleteEmbeddedChat: ((chatId: string) => void | Promise<void>) | null = null;
	export let onEmbeddedChatTitle: ((chatId: string, title: string) => void | Promise<void>) | null =
		null;

	// [Gradient] File chips in this chat open in the sources panel; embedded chats have none.
	setContext(CHAT_FILE_PANEL, ((item) => {
		if (embedded) return false;
		openFileInPanel($chatId, item);
		return true;
	}) satisfies OpenFileInPanel);

	let loading = true;
	$: chatContainerId = embedded ? 'note-chat-container' : 'chat-container';
	$: messageInputDropzoneId = embedded ? 'note-chat-input-dropzone' : 'chat-pane';

	const eventTarget = new EventTarget();
	let messageInput: MessageInput | undefined;
	let messagesRef: Messages | undefined;

	let autoScroll = true;
	let isNearTop = true;
	let processing = '';
	let messagesContainerElement: HTMLDivElement;

	let navbarElement;

	let showEventConfirmation = false;
	let eventConfirmationTitle = '';
	let eventConfirmationMessage = '';
	let eventConfirmationInput = false;
	let eventConfirmationInputPlaceholder = '';
	let eventConfirmationInputValue = '';
	let eventConfirmationInputType = '';
	let eventConfirmationInputOptions: ({ label?: string; value: string } | string)[] = [];
	let eventCallback: (value: any) => void = () => {};
	let showAskUserDialog = false;
	let askUserQuestions: any[] = [];
	let askUserAllowOther = true;
	let askUserTimeoutMs: number | null = null;

	let selectedModels = [''];
	let atSelectedModel: Model | undefined;
	// [Gradient] Refresh @ selections when the active assistant changes.
	$: if (atSelectedModel) atSelectedModel = $models.find((m) => m.id === atSelectedModel?.id);
	let selectedModelIds = [];
	$: if (atSelectedModel !== undefined) {
		selectedModelIds = [atSelectedModel.id];
	} else {
		selectedModelIds = selectedModels;
	}
	let serverContextUsage = null;
	// [Gradient] Upstream compaction metrics are separate from the agent's usage banner.
	let composerContextUsage = null;

	// [Gradient] Automatic LLM fallbacks must not inherit assistant visibility metadata.
	const getAvailableModelIds = () =>
		pickableLLMs($rawModels, $activeAssistant)
			.filter((m) => !(m?.info?.meta?.hidden ?? false))
			.map((m) => m.id);
	const getDefaultModelIds = () =>
		$config?.default_models ? $config.default_models.split(',') : [];
	const normalizeSelectedModels = (modelIds: string[] = []) => {
		const availableModels = getAvailableModelIds();
		const defaultModels = getDefaultModelIds();
		let normalized = (modelIds ?? []).filter(
			(modelId) => modelId && availableModels.includes(modelId)
		);

		if (normalized.length === 0 && $settings?.models?.length) {
			normalized = $settings.models.filter((modelId) => availableModels.includes(modelId));
		}
		if (normalized.length === 0 && defaultModels.length > 0) {
			normalized = defaultModels.filter((modelId) => availableModels.includes(modelId));
		}
		if (normalized.length === 0) {
			normalized = availableModels.length > 0 ? [availableModels[0]] : [''];
		}

		return normalized;
	};

	$: {
		const modelSearchParam =
			$page.url.searchParams.get('models') || $page.url.searchParams.get('model');

		// [Gradient] A model removed from the tenant must never leave a chat without one:
		// drop unknown ids (saved chats, settings, a refreshed model list) and fall back to
		// the user's or tenant's default when nothing is left.
		if (
			$rawModels.length > 0 &&
			(chatIdProp === '' ? !modelSearchParam : !loading) &&
			Array.isArray(selectedModels)
		) {
			const knownModels = selectedModels.filter(
				(modelId) => !modelId || $rawModels.some((m) => m.id === modelId)
			);
			const fallbackModels = knownModels.some((modelId) => modelId)
				? knownModels
				: normalizeSelectedModels(knownModels);
			if (!equal(fallbackModels, selectedModels)) {
				selectedModels = fallbackModels;
			}
		}
	}

	const estimateTokens = (value) => {
		if (value === null || value === undefined || value === '') {
			return 0;
		}
		if (typeof value !== 'string') {
			try {
				value = JSON.stringify(value);
			} catch {
				value = String(value);
			}
		}
		return Math.max(1, Math.floor(value.length / 4));
	};

	const estimateMessagesTokens = (messages) =>
		messages.reduce((total, message) => {
			let next = total + 4 + estimateTokens(message.content);
			next += estimateTokens(message.output);
			next += estimateTokens(message.tool_calls);
			next += estimateTokens(message.files);
			return next;
		}, 0);

	$: contextCompactionEnabled = Boolean(
		$config?.features?.enable_context_compaction && !$config?.features?.enable_v2_threads
	);

	const getContextThreshold = () => {
		const chatThreshold = Number(params?.compact_token_threshold);
		if (Number.isFinite(chatThreshold) && chatThreshold > 0) {
			return chatThreshold;
		}

		const modelId = atSelectedModel?.id ?? selectedModels.find((id) => id);
		const model = $models.find((item) => item.id === modelId);
		const threshold = Number(model?.info?.params?.compact_token_threshold);
		return Number.isFinite(threshold) && threshold > 0 ? threshold : null;
	};

	const getContextUsage = () => {
		if (!history?.currentId) {
			return null;
		}

		const messages = createMessagesList(history, history.currentId);
		const threshold = contextCompactionEnabled
			? (getContextThreshold() ?? serverContextUsage?.threshold ?? null)
			: null;
		const systemTokens = estimateTokens($settings?.system ?? '');
		let estimatedTokens = systemTokens;
		let hasUsageCheckpoint = false;
		let summary = '';
		let startIdx = 0;

		for (let idx = 0; idx < messages.length; idx += 1) {
			const value = messages[idx]?.contextSummary ?? messages[idx]?.context_summary;
			if (typeof value === 'string' && value.trim()) {
				summary = value;
				startIdx = idx;
			}
		}

		const activeMessages = messages.slice(startIdx);

		for (let idx = activeMessages.length - 1; idx >= 0; idx -= 1) {
			const usage = activeMessages[idx]?.usage ?? activeMessages[idx]?.info?.usage;
			const usageTokens = getUsageTokenCount(usage);
			if (usageTokens) {
				hasUsageCheckpoint = true;
				estimatedTokens = usageTokens + estimateMessagesTokens(activeMessages.slice(idx + 1));
				break;
			}
		}

		if (!hasUsageCheckpoint) {
			estimatedTokens += estimateTokens(summary) + estimateMessagesTokens(activeMessages);
		}

		return {
			tokens: estimatedTokens,
			estimated_tokens: estimatedTokens,
			threshold,
			percent: threshold > 0 ? Math.max(0, Math.round((estimatedTokens / threshold) * 100)) : null,
			source: 'estimated'
		};
	};

	$: composerContextUsage =
		getContextUsage() ?? (contextCompactionEnabled ? serverContextUsage : null);
	$: embeddedHeaderTitle = embeddedTitle || $chatTitle || $i18n.t('Chat');

	let selectedToolIds: string[] = [];
	// [Gradient] External connections are selected per chat.
	let selectedToolSourceIds: string[] = [];
	let selectedSkillIds: string[] = [];
	let selectedFilterIds: string[] = [];
	let pendingOAuthTools = [];

	let imageGenerationEnabled = false;
	let liveDocumentsState: LiveToolState = 'off';
	let liveMailState: LiveToolState = 'off';
	// [Gradient] A live family is on only with a grant. Prefetch the grant snapshots when a chat
	// loads, so a new chat's default and the composer reflect them.
	const prefetchLiveGrants = () => {
		const families: LiveFamily[] = [];
		if ($config?.features?.enable_live_documents) families.push('live_documents');
		if ($config?.features?.enable_live_mail) families.push('mail');
		if (families.length) prefetchLiveFamilies(localStorage.token, families);
	};
	const setLiveState = (family: LiveFamily, state: LiveToolState) => {
		if (family === 'mail') liveMailState = state;
		else liveDocumentsState = state;
	};
	// A new chat's families whose grant was still loading when the default was set: once it
	// arrives with a grant, the family turns on unless the user changed it in the meantime.
	let liveDefaultWait: { session: number; families: LiveFamily[] } | null = null;
	$: if (liveDefaultWait) applyLateLiveDefaults($liveGrants);
	const applyLateLiveDefaults = (grants: Record<string, boolean>) => {
		if (!liveDefaultWait) return;
		if (liveDefaultWait.session !== composerSession) {
			liveDefaultWait = null;
			return;
		}
		const waiting = liveDefaultWait.families.filter((family) => {
			const granted = liveGranted(grants, family);
			if (granted === undefined) return true;
			const state = family === 'mail' ? liveMailState : liveDocumentsState;
			if (granted && state === 'off') setLiveState(family, 'auto');
			return false;
		});
		liveDefaultWait = waiting.length ? { ...liveDefaultWait, families: waiting } : null;
	};
	// The chat's connect card connected a family: the user asked for it, so it is on.
	let liveConnectedSeen = get(liveConnected)?.seq ?? 0;
	$: if ($liveConnected && $liveConnected.seq > liveConnectedSeen) {
		liveConnectedSeen = $liveConnected.seq;
		setLiveState($liveConnected.family, 'auto');
	}
	let webSearchEnabled = false;
	let codeInterpreterEnabled = false;
	let documentWriterEnabled = true;
	let composerInitialized = false;
	let composerSettingsSave = Promise.resolve();
	const rememberComposerPreferences = (snapshot: ComposerPreferences) => {
		// [Gradient] An assistant chat starts from the assistant's selection, so its choices stay
		// with the chat and never become the user's own for chats without an assistant.
		if ($activeAssistantId) return;
		// [Gradient] External connections are remembered too: a new chat starts with the ones last chosen.
		const preferences = composerUserDefaults(snapshot);
		if (equal($settings.composerTools, preferences)) return;
		settings.update((value) => ({ ...value, composerTools: preferences }));
		composerSettingsSave = composerSettingsSave.then(async () => {
			await updateUserSettings(localStorage.token, { ui: $settings }).catch(() => {
				toast.error($i18n.t('Failed to save settings'));
			});
		});
	};
	const currentComposerPreferences = (): ComposerPreferences => ({
		webSearchEnabled,
		liveDocumentsState,
		liveMailState,
		imageGenerationEnabled,
		codeInterpreterEnabled,
		documentWriterEnabled,
		selectedToolIds,
		selectedToolSourceIds, // [Gradient]
		selectedFilterIds
	});
	let composerSession = 0;
	const restoreComposerPreferences = (value: ComposerPreferences) => {
		composerSession += 1;
		({
			webSearchEnabled,
			liveDocumentsState,
			liveMailState,
			imageGenerationEnabled,
			codeInterpreterEnabled,
			documentWriterEnabled,
			selectedToolIds,
			selectedToolSourceIds, // [Gradient]
			selectedFilterIds
		} = value);
		composerInitialized = true;
	};
	// [Gradient] The Workspace switch (feature id `workspace`); not a remembered composer preference.
	let workspaceEnabled = false;
	let webSearchActive = false;
	let showWebSearchConfirm = false;
	let pendingWebSearchPrompt: string | null = null;
	let webSearchConfirmed = false;

	$: {
		const currentModels = atSelectedModel?.id ? [atSelectedModel.id] : selectedModels;
		const allModelsSupportWebSearch =
			currentModels.filter(
				(model) => $models.find((m) => m.id === model)?.info?.meta?.capabilities?.web_search ?? true
			).length === currentModels.length;

		// [Gradient] Auto and Altijd both make web search possible. The 'always' user setting
		// and a model's default features now set the starting state (setDefaults) instead.
		webSearchActive = Boolean(
			$config?.features?.enable_web_search &&
			$user?.permissions?.features?.web_search &&
			allModelsSupportWebSearch &&
			!(
				$config?.features?.feature_strict_data_separation &&
				getHistorySide(createMessagesList(history, history.currentId)) === 'internal'
			) &&
			webSearchEnabled
		);
	}

	const openWebSearchConfirm = () => {
		window.setTimeout(() => {
			showWebSearchConfirm = true;
		}, 0);
	};

	const handleWebSearchToggle = (enabled: boolean) => {
		if (enabled && $config?.features?.enable_web_search_confirmation && !webSearchConfirmed) {
			webSearchEnabled = false;
			pendingWebSearchPrompt = null;
			openWebSearchConfirm();
		}
	};

	const resetWebSearchConfirmation = () => {
		webSearchConfirmed = false;
		pendingWebSearchPrompt = null;
		showWebSearchConfirm = false;
	};

	$: if (!webSearchActive) {
		resetWebSearchConfirmation();
	}

	let showCommands = false;

	let generating = false;
	let dragged = false;
	let generationController: AbortController | null = null;
	let threadRefreshTimer: ReturnType<typeof setTimeout> | undefined;
	onDestroy(() => {
		generationController?.abort();
		clearTimeout(threadRefreshTimer);
		if (followRAF !== null) cancelAnimationFrame(followRAF);
	});
	let contextCompactionToastId = null;

	let chat: Awaited<ReturnType<typeof getChatById>> | null = null;
	let threadPage: ProjectionPage | null = null;
	let threadVersions: ThreadVersion[] = [];
	let switchingThread = false;
	let regeneratingThread = false;
	let tags = [];

	// Read-only when viewing someone else's chat (e.g. via shared folder access)
	$: readOnly =
		chat != null &&
		($config?.features?.enable_v2_threads ? chat.readonly === true : chat.user_id !== $user?.id);
	$: if ($config?.features?.enable_v2_threads && $temporaryChatEnabled)
		temporaryChatEnabled.set(false);

	let chatOwner = null;

	const resolveChatOwner = async (userId) => {
		if (chatOwner?.id === userId) {
			return;
		}

		chatOwner = await getUserInfoById(localStorage.token, userId).catch((error) => {
			console.error(error);
			return null;
		});
	};

	$: if (readOnly && chat?.user_id) {
		void resolveChatOwner(chat.user_id);
	} else {
		chatOwner = null;
	}

	let chatTasks = [];

	// Legacy message extensions remain dynamic alongside projected messages.
	// eslint-disable-next-line @typescript-eslint/no-explicit-any
	let history: { messages: Record<string, any>; currentId: string | null } = {
		messages: {},
		currentId: null
	};

	let taskIds = null;

	// Chat Input
	let prompt = '';
	let chatFiles: ChatAttachment[] = [];
	let files: any[] = [];
	let params = {};
	let chatVariables = {};
	let showChatVariablesModal = false;
	let loadedChatIdProp = '';
	let currentDraftKey = '';

	$: toolApprovalMode =
		(params?.tool_approval_mode ?? $settings?.params?.tool_approval_mode) === 'ask'
			? 'ask'
			: 'full';

	const handleToolApprovalModeChange = async (mode: string) => {
		const tool_approval_mode = mode === 'ask' ? 'ask' : 'full';
		// [Gradient] Restoring a draft re-applies its mode on every new chat; write only what changes.
		const chatChanged = params?.tool_approval_mode !== tool_approval_mode;
		params = {
			...params,
			tool_approval_mode
		};

		if ($settings?.params?.tool_approval_mode !== tool_approval_mode) {
			settings.set({
				...$settings,
				params: {
					...($settings?.params ?? {}),
					tool_approval_mode
				}
			});
			await updateUserSettings(localStorage.token, { ui: $settings }).catch((err) => {
				console.error('[tool permissions settings]', err);
			});
		}

		if (
			!$config?.features?.enable_v2_threads &&
			chatChanged &&
			$chatId &&
			!$temporaryChatEnabled &&
			!isTemporaryChatId($chatId)
		) {
			const res = await updateChatById(localStorage.token, $chatId, { params }).catch((err) => {
				console.error('[tool permissions chat]', err);
				return null;
			});
			if (res) chat = res;
		}

		if (tool_approval_mode === 'full') {
			const messages = [...Object.values(history?.messages ?? {})].reverse() as any[];
			for (const message of messages) {
				const output = (Array.isArray(message?.output) ? message.output : []) as any[];
				const resultCallIds = new Set(
					output
						.filter((item: any) => item?.type === 'function_call_output' && item?.call_id)
						.map((item: any) => item.call_id)
				);
				const pendingCall = output.find((item: any) => {
					const callId = item?.call_id ?? item?.id;
					return (
						item?.type === 'function_call' &&
						item?.name !== 'ask_user' &&
						(item?.status === 'pending' || item?.status === 'requires_approval') &&
						callId &&
						!resultCallIds.has(callId)
					);
				});
				const callId = pendingCall?.call_id ?? pendingCall?.id;
				if (!message?.id || !callId) {
					continue;
				}

				const res = await resolveChatMessageToolCall(
					localStorage.token,
					threadPage?.thread_id ?? $chatId,
					message.id,
					callId,
					'approve'
				).catch(async (error) => {
					toast.error(`${error}`);
					await loadChat();
					return null;
				});
				if (res) onToolCallResolved(res);
				break;
			}
		}
	};

	const parseToolArguments = (args) => {
		if (!args) {
			return {};
		}
		let value = args;
		while (typeof value === 'string') {
			try {
				value = JSON.parse(value);
			} catch {
				break;
			}
		}
		return typeof value === 'object' && value !== null && !Array.isArray(value) ? value : {};
	};

	const getPendingAskUserFromMessage = (message) => {
		if (message?.role !== 'assistant' || !Array.isArray(message.output)) {
			return null;
		}

		const call = message.output.find(
			(item) =>
				item?.type === 'function_call' &&
				item?.name === 'ask_user' &&
				item?.status === 'pending' &&
				(item?.call_id || item?.id)
		);

		if (call) {
			return { message, call, args: parseToolArguments(call.arguments) };
		}

		return null;
	};

	const findPendingAskUser = (chatHistory) => {
		if (!chatHistory?.messages) {
			return null;
		}
		const messages = chatHistory.currentId
			? createMessagesList(chatHistory, chatHistory.currentId)
			: Object.values(chatHistory.messages);
		for (const message of [...messages].reverse()) {
			const pending = getPendingAskUserFromMessage(message);
			if (pending) return pending;
		}
		return null;
	};

	const messageHasPendingAskUser = (message) => {
		return !!getPendingAskUserFromMessage(message);
	};

	const answerPendingAskUser = async (messageId, callId, answers, timedOut = false) => {
		if (!$chatId || !messageId || !callId) {
			return;
		}

		const res = await resolveChatMessageToolCall(
			localStorage.token,
			threadPage?.thread_id ?? $chatId,
			messageId,
			callId,
			'answer',
			{
				answers,
				timed_out: timedOut
			}
		).catch(async (error) => {
			toast.error(`${error}`);
			await loadChat();
		});
		onToolCallResolved(res);
	};

	const rejectPendingAskUser = async (messageId, callId) => {
		if (!$chatId || !messageId || !callId) {
			return;
		}

		const res = await resolveChatMessageToolCall(
			localStorage.token,
			threadPage?.thread_id ?? $chatId,
			messageId,
			callId,
			'reject'
		).catch(async (error) => {
			toast.error(`${error}`);
			await loadChat();
		});
		onToolCallResolved(res);
	};

	$: pendingAskUser = findPendingAskUser(history);
	$: savedAskUserPrompt = pendingAskUser
		? {
				show: true,
				questions: Array.isArray(pendingAskUser.args?.questions)
					? pendingAskUser.args.questions
					: [],
				allowOther: pendingAskUser.args?.allow_other !== false,
				timeoutMs: null,
				onConfirm: (value) => {
					void answerPendingAskUser(
						pendingAskUser.message.id,
						pendingAskUser.call.call_id || pendingAskUser.call.id,
						value?.answers ?? {},
						false
					);
				},
				onCancel: () => {
					void rejectPendingAskUser(
						pendingAskUser.message.id,
						pendingAskUser.call.call_id || pendingAskUser.call.id
					);
				}
			}
		: null;

	$: socketAskUserPrompt = {
		show: showAskUserDialog,
		questions: askUserQuestions,
		allowOther: askUserAllowOther,
		timeoutMs: askUserTimeoutMs,
		onConfirm: (value) => {
			showAskUserDialog = false;
			eventCallback(value);
		},
		onCancel: () => {
			showAskUserDialog = false;
			eventCallback({ status: 'cancelled', answers: {} });
		}
	};

	const mergeChatVariableSchemas = (modelIds = [], availableModels = []) => {
		const byKey: Record<string, any> = {};
		const conflicts: any[] = [];

		for (const modelId of modelIds.filter(Boolean)) {
			const fields =
				availableModels.find((model) => model.id === modelId)?.info?.meta?.chat_variables_schema
					?.fields ?? [];
			for (const rawField of fields) {
				const field = {
					...rawField,
					type: rawField?.type ?? 'text',
					required: Boolean(rawField?.required)
				};
				if (!field?.key) continue;
				const { required, ...shape } = field;

				const existing = byKey[field.key];
				if (!existing) {
					byKey[field.key] = {
						field,
						modelIds: [modelId],
						shape
					};
					continue;
				}

				if (!equal(existing.shape, shape)) {
					conflicts.push({
						key: field.key,
						modelIds: [...existing.modelIds, modelId]
					});
					continue;
				}

				existing.field = {
					...existing.field,
					required: existing.field.required || field.required
				};
				existing.modelIds.push(modelId);
			}
		}

		return {
			fields: Object.values(byKey).map((item: any) => item.field),
			conflicts
		};
	};

	const hasValue = (value) => value !== undefined && value !== null && value !== '';

	const getChatVariablesForm = (modelIds = [], values = {}, availableModels = []) => {
		const { fields, conflicts } = mergeChatVariableSchemas(modelIds, availableModels);
		const empty =
			fields.length > 0 &&
			fields.every((field) => !hasValue(values?.[field.key]) && !hasValue(field.default));
		const missing = fields.some(
			(field) => field.required && !hasValue(values?.[field.key]) && !hasValue(field.default)
		);
		const variables = fields.reduce(
			(acc, field) => {
				const { key, ...inputField } = field;
				acc[key] = {
					...inputField,
					default: hasValue(values?.[key]) ? values[key] : inputField.default
				};
				return acc;
			},
			{} as Record<string, any>
		);

		return { conflicts, empty, missing, variables };
	};

	const saveChatVariables = async (values) => {
		chatVariables = { ...chatVariables, ...values };

		if (
			!$config?.features?.enable_v2_threads &&
			$chatId &&
			!$temporaryChatEnabled &&
			!isTemporaryChatId($chatId)
		) {
			const res = await updateChatById(localStorage.token, $chatId, {}, chatVariables).catch(
				(err) => {
					console.error('[chat variables save]', err);
					toast.error($i18n.t('Failed to save chat variables'));
					return null;
				}
			);
			if (res) chat = res;
		}
	};

	const onToolCallResolved = (res) => {
		const newTaskIds = res?.task_ids ?? (res?.task_id ? [res.task_id] : []);
		if (newTaskIds.length > 0) {
			taskIds = [...(taskIds ?? []), ...newTaskIds];
		}
	};

	// [Claude] GRA-892: a message's card answers the agent's question; the turn then streams on into that message,
	// through the socket as a chat task, or (platform threads, temporary chats) in the answer's own response.
	// A yes to all covers the calls its card listed; their questions are answered as they come, one by one.
	const coveredCalls = new Map<string, Set<string>>();
	const answering = new Set<string>();

	const answerToolQuestion: AnswerToolQuestion = async (
		messageId,
		question,
		approve,
		all = false
	) => {
		if (approve && all) coveredCalls.set(messageId, coveredAhead(question));
		else coveredCalls.delete(messageId);
		return answerCovered(messageId, question, approve);
	};

	// Send one answer, then a yes to each question that follows on the message while a yes to all covers its call.
	const answerCovered = async (
		messageId: string,
		question: ToolQuestion,
		approve: boolean
	): Promise<AnswerOutcome> => {
		answering.add(messageId);
		try {
			let outcome = await sendToolAnswer(messageId, question, approve);
			while (outcome.ok) {
				const next = history.messages[messageId]?.question;
				if (!takeCovered(coveredCalls.get(messageId), next)) break;
				outcome = await sendToolAnswer(messageId, next as ToolQuestion, true);
			}
			if (!outcome.ok) coveredCalls.delete(messageId);
			return outcome;
		} finally {
			answering.delete(messageId);
		}
	};

	const sendToolAnswer = async (
		messageId: string,
		question: ToolQuestion,
		approve: boolean
	): Promise<AnswerOutcome> => {
		const conversation = $chatId;
		if (!conversation || !history.messages[messageId]) {
			return {
				ok: false,
				message: $i18n.t('Your answer could not be sent. Try again.'),
				ended: false
			};
		}
		const v2 = $config?.features?.enable_v2_threads;
		const controller = new AbortController();
		let running = false;
		const run = () => {
			if (running || $chatId !== conversation || !history.messages[messageId]) return;
			running = true;
			history.messages[messageId].question = null;
			history.messages[messageId].done = false;
			history = history;
			followStreamingResponse(messageId);
		};
		try {
			const result = await answerQuestion(
				localStorage.token,
				v2 ? (threadPage?.thread_id ?? conversation) : conversation,
				messageId,
				{ answering: question.id, approve },
				{
					language: $i18n.language,
					signal: controller.signal,
					accepted: () => {
						generationController = controller;
						generating = true;
						run();
					},
					chunk: async (data) => {
						if ($chatId === conversation && history.messages[messageId])
							await chatCompletionEventHandler(data, history.messages[messageId], conversation);
					}
				}
			);
			if (result.task_ids.length > 0) {
				onToolCallResolved(result);
				run();
			}
			return { ok: true };
		} catch (error) {
			if (error instanceof AnswerRefused) {
				// Only this card goes: a question that replaced it meanwhile arrives on the socket.
				const shown = history.messages[messageId]?.question as { id?: string } | null | undefined;
				if (error.ended && $chatId === conversation && shown?.id === question.id) {
					history.messages[messageId].question = null;
					history = history;
				}
				return { ok: false, message: error.message, ended: error.ended };
			}
			if ((error as Error)?.name === 'AbortError') return { ok: true };
			console.error(error);
			return {
				ok: false,
				message: $i18n.t('Your answer could not be sent. Try again.'),
				ended: false
			};
		} finally {
			if (generationController === controller) {
				generationController = null;
				generating = false;
			}
		}
	};
	setContext(TOOL_QUESTION, answerToolQuestion);

	let oldSelectedModelIds = [''];
	$: if (!equal(selectedModelIds, oldSelectedModelIds)) {
		onSelectedModelIdsChange();
	}

	const onSelectedModelIdsChange = () => {
		resetInput();
		oldSelectedModelIds = structuredClone(selectedModelIds);
	};

	const mergeFiles = (current, incoming) => {
		const seen = new Set();
		return [...(incoming ?? []), ...(current ?? [])].filter((file) => {
			const key = `${file?.type ?? ''}:${file?.id ?? file?.url ?? file?.name ?? ''}`;
			if (seen.has(key)) return false;
			seen.add(key);
			return true;
		});
	};

	// [Gradient] A draft restores text and files only. Tool states come from the chat's saved
	// features or the user's last choice: a remounted composer writes its defaults into the
	// draft, so restoring states from it turned the user's choices back off.
	const restoreChatInput = async (storageChatInput: string | null) => {
		if ($config?.features?.enable_v2_threads || !storageChatInput || $temporaryChatEnabled) {
			return false;
		}

		try {
			const input = JSON.parse(storageChatInput);
			prompt = input.prompt ?? '';
			messageInput?.setText(prompt);
			files = input.files ?? [];
			if (input.toolApprovalMode) {
				await handleToolApprovalModeChange(input.toolApprovalMode);
			}
			return true;
		} catch (e) {
			return false;
		}
	};

	const withSelectedText = (text: string) =>
		embedded && selectedText?.trim()
			? `${text}\n\nSelected note text for replace_note_content operations:\n${selectedText.trim()}`
			: text;
	const noteChatDebug = (message: string, data: Record<string, unknown> = {}) => {
		if (!embedded) return;
		console.info('[note-chat]', message, {
			chatIdProp,
			activeChatId: $chatId,
			loading,
			...data
		});
	};

	$: if (chatIdProp && chatIdProp !== loadedChatIdProp) {
		noteChatDebug('chatIdProp changed; loading linked chat', {
			previousChatIdProp: loadedChatIdProp
		});
		loadedChatIdProp = chatIdProp;
		navigateHandler();
	}

	$: if (embedded && embeddedDraftKey && embeddedDraftKey !== currentDraftKey) {
		noteChatDebug('embedded draft requested', { embeddedDraftKey });
		currentDraftKey = embeddedDraftKey;
		initEmbeddedDraft();
	}

	let saveControlsTimer;
	$: if (!loading && !$temporaryChatEnabled && $chatId && params && chatFiles) {
		clearTimeout(saveControlsTimer);
		saveControlsTimer = setTimeout(saveControls, 400);
	}

	const navigateHandler = async () => {
		noteChatDebug('navigateHandler start');
		prefetchLiveGrants();
		// Mark the outgoing chat as read before loading the new one.
		// $chatId still holds the previous chat here — loadChat() updates it.
		if (
			!$config?.features?.enable_v2_threads &&
			$chatId &&
			$chatId !== chatIdProp &&
			!$temporaryChatEnabled
		) {
			noteChatDebug('marking outgoing chat read', { outgoingChatId: $chatId });
			updateLastReadAt($chatId);
		}

		clearTimeout(saveControlsTimer);
		await saveControls();
		await chatSaveQueue;
		loading = true;

		prompt = '';
		messageInput?.setText('');

		files = [];
		composerInitialized = false;
		workspaceEnabled = false;

		const storageChatInput = sessionStorage.getItem(
			`chat-input${chatIdProp ? `-${chatIdProp}` : ''}`
		);

		const loadResult = chatIdProp ? await loadChat(true) : 'not_found';

		if (loadResult === 'aborted') {
			return; // a newer navigateHandler is in charge; don't reset loading or redirect
		}

		noteChatDebug('loadChat completed inside navigateHandler', { loadResult });
		if (loadResult === 'loaded') {
			await tick();
			loading = false;
			noteChatDebug('embedded chat loading false');
			window.setTimeout(() => scrollToBottom(), 0);

			await tick();

			// Mark chat read when initially loading it
			if (chatIdProp && !$temporaryChatEnabled) {
				updateLastReadAt(chatIdProp);
			}

			// Process any queued requests if the chat is idle
			const lastMessage = history.currentId ? history.messages[history.currentId] : null;
			const isIdle = !lastMessage || lastMessage.role !== 'assistant' || lastMessage.done;
			if (isIdle) {
				await processNextInQueue(chatIdProp);
			}

			if (!(await restoreChatInput(storageChatInput))) {
				await setDefaults();
			}

			messageInput?.focus({ preventScroll: true });
		} else if (!embedded) {
			await goto('/');
		} else {
			loading = false;
			console.warn('[note-chat] embedded load failed; clearing spinner', {
				chatIdProp,
				activeChatId: $chatId
			});
		}
	};

	const initEmbeddedDraft = async () => {
		assistantDefaultModelBlocked.set(false);
		// [Gradient] An embedded draft is a new chat too, without a sticky assistant.
		selectedModels = reconcileAssistantSelection(llmSelection(selectedModels));
		clearTimeout(saveControlsTimer);
		await saveControls();

		if (!$config?.features?.enable_v2_threads && $chatId && !$temporaryChatEnabled) {
			updateLastReadAt($chatId);
		}

		loading = true;
		loadedChatIdProp = '';
		chat = null;
		threadPage = null;
		threadVersions = [];
		tags = [];
		taskIds = null;
		chatTasks = [];
		serverContextUsage = null;
		history = {
			messages: {},
			currentId: null
		};
		params = {};
		chatVariables = {};
		chatFiles = [];
		files = [];
		composerInitialized = false;
		restoreComposerPreferences(composerPreferences(composerUserDefaults($settings.composerTools)));
		workspaceEnabled = false;
		prompt = '';
		messageInput?.setText('');
		await chatId.set('');
		await chatTitle.set('');

		await setDefaults();
		loading = false;
		await tick();
		messageInput?.focus({ preventScroll: true });
	};

	const onSelect = async (e) => {
		const { type, data } = e;

		if (type === 'prompt') {
			// Handle prompt selection
			messageInput?.setText(data, async () => {
				if (!($settings?.insertSuggestionPrompt ?? false)) {
					await tick();
					submitHandler(prompt);
				}
			});
		}
	};

	$: if (selectedModels && chatIdProp !== '') {
		saveSessionSelectedModels();
	}

	let lastSavedFeatures = '';
	$: composerSnapshot = composerPreferences({
		webSearchEnabled,
		liveDocumentsState,
		liveMailState,
		imageGenerationEnabled,
		codeInterpreterEnabled,
		documentWriterEnabled,
		selectedToolIds,
		selectedToolSourceIds, // [Gradient]
		selectedFilterIds
	});
	$: if (composerInitialized && !loading && !settingDefaults) {
		const current = JSON.stringify(composerSnapshot);
		if (current !== lastSavedFeatures) {
			lastSavedFeatures = current;
			rememberComposerPreferences(composerSnapshot);
			if ($chatId && !$temporaryChatEnabled && history?.currentId) {
				saveChatHandler($chatId, history);
			}
		}
	}

	// [Gradient] The Workspace switch is stored with the chat as soon as it changes, so a reload
	// or reopening the chat never brings back an older state.
	let lastSavedWorkspace = false;
	$: if (workspaceEnabled !== lastSavedWorkspace && !loading && !settingDefaults) {
		lastSavedWorkspace = workspaceEnabled;
		if ($chatId && !$temporaryChatEnabled && history?.currentId) {
			saveChatHandler($chatId, history);
		}
	}

	// [Gradient] What a chat stores and a turn carries: the composer choices and the Workspace switch.
	const chatFeatures = () => ({
		...composerFeatures(currentComposerPreferences()),
		workspace: workspaceEnabled
	});

	const saveSessionSelectedModels = () => {
		const selectedModelsString = JSON.stringify(selectedModels);
		if (
			selectedModels.length === 0 ||
			(selectedModels.length === 1 && selectedModels[0] === '') ||
			sessionStorage.selectedModels === selectedModelsString
		) {
			return;
		}
		sessionStorage.selectedModels = selectedModelsString;
	};

	const continueOAuthRedirect = async () => {
		if (pendingOAuthTools.length === 0) {
			sessionStorage.removeItem('oauthRedirectInProgressToolId');
			return;
		}

		if (chatIdProp) {
			return;
		}

		const nextTool = pendingOAuthTools[0];
		if (sessionStorage.getItem('oauthRedirectInProgressToolId') === nextTool.id) {
			sessionStorage.removeItem('oauthRedirectInProgressToolId');
			return;
		}

		await oauthRedirectHandler(nextTool);
	};

	// [Gradient] Refresh defaults only when assistant identity changes, never on history updates.
	// Picking or removing an assistant in a chat not yet started sets its starting state again.
	let oldActiveAssistantId = $activeAssistantId;
	$: if ($activeAssistantId !== oldActiveAssistantId) {
		oldActiveAssistantId = $activeAssistantId;
		if (!history?.currentId) {
			if (!chatIdProp) composerInitialized = false;
			resetInput();
		}
	}
	const resetInput = async () => {
		if (selectedModelIds.filter((id) => id).length > 0) {
			await setDefaults();
		}
	};

	/** Check whether a terminal ID references an available system or direct terminal. */
	const isTerminalAvailable = (tid: string): boolean => {
		return (
			($terminalServers ?? []).some((t) => t.id && t.id === tid) ||
			($settings?.terminalServers ?? []).some((s) => s.url === tid)
		);
	};

	$: if (
		$terminalServers !== null &&
		$selectedTerminalId &&
		!isTerminalAvailable($selectedTerminalId)
	) {
		selectedTerminalId.set(null);
	}

	let settingDefaults = false;
	const setDefaults = async (newChat = false) => {
		if (settingDefaults || composerInitialized || (chatIdProp && !newChat)) return;
		// [Gradient] An assistant sets the starting state of every new chat with it: its selected
		// functionalities, tools and filters are on, the rest off. The user's own saved
		// choices (composerTools) start chats without an assistant.
		if (!$activeAssistant && $settings.composerTools) {
			restoreComposerPreferences(
				composerPreferences(composerUserDefaults($settings.composerTools))
			);
			return;
		}
		settingDefaults = true;
		let liveWaiting: LiveFamily[] = [];
		let assistantFeatureIds: string[] | null = null;

		try {
			if (!$tools) {
				tools.set(isFeatureEnabled('tools') ? await getTools(localStorage.token) : []);
			}
			if (!$functions) {
				functions.set(
					$config?.features?.enable_functions ? await getFunctions(localStorage.token) : []
				);
			}
			// [Gradient] Until the user has chosen (composerTools), the tools the model decides on
			// start on: web search, the document writer, OneDrive search and mail search. Strict
			// data separation starts web search off, unless the user turned it on in Settings: it may
			// reach the open internet, which would lock a fresh chat away from internal documents
			// before anything is sent. OneDrive and mail search ask for consent on their first use.
			const assistant = $activeAssistant;
			assistantFeatureIds = assistant ? (assistant.info?.meta?.defaultFeatureIds ?? []) : null;
			const starts = (id: string) => assistantFeatureIds?.includes(id) ?? true;
			if (assistantFeatureIds) {
				imageGenerationEnabled = false;
				codeInterpreterEnabled = false;
				selectedToolIds = [];
				selectedSkillIds = [];
				selectedFilterIds = [];
			}
			if (assistantFeatureIds || !history?.currentId) {
				const webSearchAllowed =
					$config?.features?.enable_web_search && $user?.permissions?.features?.web_search;
				const always = ($settings?.webSearch ?? null) === 'always';
				const strict = $config?.features?.feature_strict_data_separation ?? false;
				// An assistant's web search starts on under strict separation too.
				webSearchEnabled = Boolean(
					webSearchAllowed && (assistantFeatureIds ? starts('web_search') : always || !strict)
				);
				documentWriterEnabled = starts('document_writer');
				// OneDrive and mail search start on only with a grant; without one the composer
				// offers to connect instead. A grant still loading is applied when it arrives.
				const documentsOffered =
					Boolean($config?.features?.enable_live_documents) && starts('live_documents');
				const mailOffered = Boolean($config?.features?.enable_live_mail) && starts('live_mail');
				const documentsGranted = liveGranted($liveGrants, 'live_documents');
				const mailGranted = liveGranted($liveGrants, 'mail');
				liveDocumentsState = liveDefaultState(documentsOffered, documentsGranted);
				liveMailState = liveDefaultState(mailOffered, mailGranted);
				if (documentsOffered && documentsGranted === undefined) liveWaiting.push('live_documents');
				if (mailOffered && mailGranted === undefined) liveWaiting.push('mail');
			}

			if (selectedModels.length !== 1 && !atSelectedModel) {
				return;
			}

			const model = atSelectedModel ?? $models.find((m) => m.id === selectedModels[0]);
			if (model) {
				// Set Default Tools
				if (model?.info?.meta?.toolIds) {
					const defaultIds = [
						...new Set(
							[...(model?.info?.meta?.toolIds ?? [])].filter((id) =>
								$tools.find((t) => t.id === id)
							)
						)
					];

					// Separate unauthenticated OAuth tools
					const unauthed = [];
					const authed = [];
					for (const id of defaultIds) {
						const tool = $tools.find((t) => t.id === id);
						if (tool && tool.authenticated === false) {
							const parts = id.split(':');
							const serverId = parts.at(-1) ?? id;
							const authType =
								parts.length > 1 ? (parts[0] === 'server' ? parts[1] : parts[0]) : null;
							unauthed.push({ id, name: tool.name ?? id, serverId, authType });
						} else {
							authed.push(id);
						}
					}
					selectedToolIds = authed;
					pendingOAuthTools = unauthed;
					await continueOAuthRedirect();
				} else if (!assistantFeatureIds && $settings?.tools) {
					selectedToolIds = $settings.tools;
				} else {
					selectedToolIds = selectedToolIds.filter((id) => !id.startsWith('direct_server:'));
				}

				// Set Default Filters (Toggleable only)
				if (model?.info?.meta?.defaultFilterIds) {
					selectedFilterIds = model.info.meta.defaultFilterIds.filter((id) =>
						model?.filters?.find((f) => f.id === id)
					);
				}

				// Set Default Features
				const defaultFeatureIds: string[] | undefined =
					assistantFeatureIds ?? model?.info?.meta?.defaultFeatureIds;
				if (defaultFeatureIds) {
					if (
						model.info?.meta?.capabilities?.['image_generation'] &&
						$config?.features?.enable_image_generation &&
						$user?.permissions?.features?.image_generation
					) {
						imageGenerationEnabled = defaultFeatureIds.includes('image_generation');
					}

					if (
						model.info?.meta?.capabilities?.['web_search'] &&
						$config?.features?.enable_web_search &&
						$user?.permissions?.features?.web_search
					) {
						// [Gradient] A default-on web search starts on, also under strict separation;
						// otherwise the chat keeps the starting state set above.
						if (defaultFeatureIds.includes('web_search')) {
							webSearchEnabled = true;
						}
					}

					if (
						model.info?.meta?.capabilities?.['code_interpreter'] &&
						$config?.features?.enable_code_interpreter &&
						$user?.permissions?.features?.code_interpreter
					) {
						codeInterpreterEnabled = defaultFeatureIds.includes('code_interpreter');
					}

					// [Gradient] The workspace switch follows the model default; it is not a saved composer choice.
					if (model.info?.meta?.capabilities?.['workspace'] && sandboxAvailable()) {
						workspaceEnabled = defaultFeatureIds.includes('workspace');
					}
				}

				// Set Default Terminal — only if the referenced terminal actually exists
				if (model?.info?.meta?.terminalId) {
					const tid = model.info.meta.terminalId;
					if (isTerminalAvailable(tid)) {
						selectedTerminalId.set(tid);
					}
				}
			}
		} finally {
			if (!composerInitialized) {
				restoreComposerPreferences(
					composerPreferences(
						assistantFeatureIds ? {} : composerUserDefaults($settings.composerTools),
						currentComposerPreferences()
					)
				);
			}
			liveDefaultWait = liveWaiting.length
				? { session: composerSession, families: liveWaiting }
				: null;
			settingDefaults = false;
		}
	};

	const showMessage = async (message, scroll = true, save = true) => {
		const _chatId = JSON.parse(JSON.stringify($chatId));
		let _messageId = JSON.parse(JSON.stringify(message.id));

		let messageChildrenIds = [];
		if (_messageId === null) {
			messageChildrenIds = Object.keys(history.messages).filter(
				(id) => history.messages[id].parentId === null
			);
		} else {
			messageChildrenIds = history.messages[_messageId].childrenIds;
		}

		while (messageChildrenIds.length !== 0) {
			_messageId = messageChildrenIds.at(-1);
			messageChildrenIds = history.messages[_messageId].childrenIds;
		}

		history.currentId = _messageId;

		await tick();

		if (($settings?.scrollOnBranchChange ?? true) && scroll) {
			const messageElement = document.getElementById(`message-${message.id}`);
			if (messageElement) {
				messageElement.scrollIntoView({ behavior: 'smooth', block: 'start' });
			}
		}

		await tick();
		await tick();
		await tick();

		if (save) {
			saveChatHandler(_chatId, history);
		}
	};

	const updateLastReadAt = (id) => {
		if ($config?.features?.enable_v2_threads) {
			void markConversationRead(localStorage.token, id).catch(console.error);
			return;
		}
		$socket?.emit('events:chat', {
			chat_id: id,
			data: { type: 'last_read_at' }
		});
	};

	const terminalEventHandler = (type: string, data: any) => {
		if (type === 'terminal:display_file') {
			if (!data?.path) return;
			if ($settings?.terminalFileDisplay === 'inline') return;
			displayFileHandler(data.path, { showControls, showFileNavPath }, { page: data?.page });
		} else if (type === 'terminal:write_file' || type === 'terminal:replace_file_content') {
			if (!data?.path) return;
			showFileNavDir.set(data.path);
		} else if (type === 'terminal:run_command') {
			showFileNavDir.set('/');
		}
	};

	const dismissContextCompactionToast = () => {
		if (contextCompactionToastId !== null) {
			toast.dismiss(contextCompactionToastId);
			contextCompactionToastId = null;
		}
	};

	const handleContextCompactionStatus = (status) => {
		if (status?.action !== 'context_compaction') {
			return;
		}

		if (status?.done) {
			if (contextCompactionToastId !== null) {
				if (status?.error) {
					toast.error($i18n.t('Context compaction failed'), {
						id: contextCompactionToastId,
						duration: 3000
					});
				} else {
					toast.success($i18n.t('Context compacted'), {
						id: contextCompactionToastId,
						duration: 1800
					});
				}
				contextCompactionToastId = null;
			}
			return;
		}

		if (contextCompactionToastId === null) {
			contextCompactionToastId = toast.loading($i18n.t('Compacting context'), {
				duration: Infinity
			});
		}
	};

	const fileStatusHandler = (data: {
		file_id: string;
		status: string;
		error?: string;
		collection_name?: string;
	}) => {
		const update = (file: ChatAttachment) =>
			file.id === data.file_id
				? {
						...file,
						status: data.status === 'completed' ? 'uploaded' : data.status,
						...(data.collection_name ? { collection_name: data.collection_name } : {}),
						error: data.error
					}
				: file;
		chatFiles = chatFiles.map(update);
		for (const message of Object.values(history.messages) as { files?: ChatAttachment[] }[]) {
			if (message.files) message.files = message.files.map(update);
		}
		history = history;
		chatRequestQueues.update((q) => applyFileStatus(q, data));
		processNextInQueue($chatId);
		const idx = files.findIndex((f) => f.id === data.file_id);
		if (idx < 0) return;

		if (data.status === 'completed') {
			files[idx].status = 'uploaded';
			if (data.collection_name) {
				files[idx].collection_name = data.collection_name;
			}
		} else if (data.status === 'failed') {
			toast.error(
				$i18n.t('File processing failed: {{error}}', {
					error: data.error || 'Unknown error'
				})
			);
			files = files.filter((f) => f.id !== data.file_id);
		}

		files = files;
	};

	const chatEventHandler = async (event, cb) => {
		if (event.chat_id === $chatId) {
			await tick();
			const type = event?.data?.type ?? null;
			if (type === 'chat:reload') {
				await loadChat();
				return;
			}
			if (type === 'chat:list') {
				return;
			}
			if (type === 'chat:title') {
				const title = event.data.data;
				chatTitle.set(title);
				if (embedded && $chatId) {
					await onEmbeddedChatTitle?.($chatId, title);
				}
				await refreshChatList(localStorage.token);
				return;
			}
			if (type === 'chat:tags') {
				if ($config?.features?.enable_v2_threads) {
					tags = event.data.data.map((name: string) => ({ name }));
					void getAllTags(localStorage.token)
						.then((value) => allTags.set(value))
						.catch(console.error);
					return;
				}
				chat = await getChatById(localStorage.token, $chatId);
				tags = await getTagsById(localStorage.token, $chatId);
				allTags.set(await getAllTags(localStorage.token));
				return;
			}
			let message = history.messages[event.message_id];

			if (message) {
				const data = event?.data?.data ?? null;

				if (type === 'status') {
					// [Claude] A v2 tool call shows as running, then as done: the later status of one call replaces the
					// earlier, so the list keeps one line per call.
					const earlier = data?.call_id
						? (message?.statusHistory ?? []).findIndex((status) => status?.call_id === data.call_id)
						: -1;
					if (earlier >= 0) {
						message.statusHistory[earlier] = data;
					} else if (message?.statusHistory) {
						message.statusHistory.push(data);
					} else {
						message.statusHistory = [data];
					}
				} else if (type === 'context_compaction') {
					handleContextCompactionStatus(data);
				} else if (type === 'chat:active') {
					if (!data?.active) {
						taskIds = null;
						if (
							$chatId &&
							!$temporaryChatEnabled &&
							hasPendingAssistantLeaf(event?.message_id ?? null)
						) {
							await loadChat();
						}
						if ($chatId && !$temporaryChatEnabled) {
							updateLastReadAt($chatId);
						}
					}
				} else if (type === 'response:completion') {
					responseCompletionEventHandler(data, message);
				} else if (type === 'chat:completion') {
					chatCompletionEventHandler(data, message, event.chat_id);
				} else if (type === 'chat:tasks:cancel') {
					markSettled(event.message_id);
					dismissContextCompactionToast();
					if (event.message_id === history.currentId) {
						taskIds = null;
						// Set all response messages to done
						for (const messageId of history.messages[message.parentId].childrenIds) {
							history.messages[messageId].done = true;
						}
						await processNextInQueue($chatId);
					} else {
						message.done = true;
					}
				} else if (type === 'chat:message:delta' || type === 'message') {
					message.content += data.content;
				} else if (type === 'chat:message' || type === 'replace') {
					message.content = data.content;
				} else if (type === 'chat:message:files' || type === 'files') {
					const previous = new Set((message.files ?? []).map((file: ChatAttachment) => file.id));
					const shown = new Set(
						(message.files ?? []).filter(isDeliveredFile).map((f) => f.object_id)
					);
					message.files = data.files;
					// [Gradient] A newly delivered workspace file opens the document panel, like a generated document.
					const delivered = (data.files ?? [])
						.filter(isDeliveredFile)
						.filter((file) => !shown.has(file.object_id));
					if (delivered.length && ($settings?.detectDocuments ?? true) && !$mobile) {
						requestedWorkspaceFile.set(delivered.at(-1) ?? null);
						showDocument.set(true);
						showControls.set(true);
						openDocumentTabSignal.update((n) => n + 1);
					}
					chatFiles = mergeFiles(
						chatFiles,
						message.files.filter(
							(file: ChatAttachment) =>
								file.source &&
								(!previous.has(file.id) || chatFiles.some((item) => item.id === file.id))
						)
					);
				} else if (type === 'chat:message:notices') {
					// [Claude] Chat items the v2 turn ran without; deleted ones also leave the chat's selection.
					const { notices, removed } = turnNotices(data);
					message.notices = notices;
					chatFiles = withoutRemoved(chatFiles, removed);
				} else if (type === 'action_required') {
					message.action_required = data;
				} else if (type === 'chat:message:question') {
					// [Claude] GRA-892: the agent's question before a tool call that changes data, or none.
					message.question = data?.question ?? null;
					// A question that arrives after its answer's request ended (a saved chat's socket) and that a yes
					// to all covers is answered here; one that arrives while the answer still streams, by its sender.
					if (
						!answering.has(message.id) &&
						takeCovered(coveredCalls.get(message.id), message.question)
					) {
						void answerCovered(message.id, message.question, true).then((outcome) => {
							if (!outcome.ok) toast.error(outcome.message);
						});
					}
				} else if (type === 'chat:message:tasks') {
					chatTasks = data.tasks;
				} else if (type === 'chat:message:embeds' || type === 'embeds') {
					message.embeds = data.embeds;

					// Auto-scroll to the embed once it's rendered in the DOM
					await tick();
					setTimeout(() => {
						const embedEl = document.getElementById(`${event.message_id}-embeds-container`);
						if (embedEl) {
							embedEl.scrollIntoView({ behavior: 'smooth', block: 'center' });
						}
					}, 100);
				} else if (type === 'chat:message:error') {
					message.error = data.error;
				} else if (type === 'chat:message:follow_ups') {
					message.followUps = data.follow_ups;

					if (shouldAutoScrollResponse()) {
						scrollToBottom('smooth');
					}
				} else if (type === 'chat:outlet') {
					// Outlet filter ran on backend — sync in-memory state
					const outletMessages = data.messages ?? [];
					for (const msg of outletMessages) {
						if (msg?.id && history.messages[msg.id]) {
							const existing = history.messages[msg.id];
							if (existing.content !== msg.content) {
								history.messages[msg.id] = {
									...existing,
									originalContent: existing.content,
									...msg
								};
							}
						}
					}
					history = history;
					return; // Patches history.messages directly; skip the trailing write-back.
				} else if (type === 'chat:message:favorite') {
					// Update message favorite status
					message.favorite = data.favorite;
				} else if (type === 'present_ui') {
					// [Gradient] Generative-UI directive from the agent service.
					// Payload: { name: '<component>', props: {...} }. The
					// PresentUIDispatcher inside ResponseMessage reads
					// message.uiBlocks and renders the matching component.
					if (data?.name) {
						const block = {
							id:
								(typeof crypto !== 'undefined' && crypto?.randomUUID?.()) ||
								`ui-${Date.now()}-${Math.random().toString(36).slice(2)}`,
							name: data.name,
							props: data.props ?? {}
						};
						if (Array.isArray(message?.uiBlocks)) {
							message.uiBlocks.push(block);
						} else {
							message.uiBlocks = [block];
						}
					}
				} else if (type === 'source' || type === 'citation') {
					if (data?.type === 'code_execution') {
						// Code execution; update existing code execution by ID, or add new one.
						if (!message?.code_executions) {
							message.code_executions = [];
						}

						const existingCodeExecutionIndex = message.code_executions.findIndex(
							(execution) => execution.id === data.id
						);

						if (existingCodeExecutionIndex !== -1) {
							message.code_executions[existingCodeExecutionIndex] = data;
						} else {
							message.code_executions.push(data);
						}

						message.code_executions = message.code_executions;
					} else {
						// Regular source.
						if (message?.sources) {
							message.sources.push(data);
						} else {
							message.sources = [data];
						}
						// [Gradient] Reassign to trigger Svelte reactivity so inline `[N]`
						// pills resolve as soon as their source arrives, instead of
						// waiting for `done` to flip and force a re-render.
						message.sources = message.sources;
					}
				} else if (type === 'notification') {
					const toastType = data?.type ?? 'info';
					const toastContent = data?.content ?? '';

					if (toastType === 'success') {
						toast.success(toastContent);
					} else if (toastType === 'error') {
						toast.error(toastContent);
					} else if (toastType === 'warning') {
						toast.warning(toastContent);
					} else {
						toast.info(toastContent);
					}
				} else if (type === 'confirmation') {
					eventCallback = cb;

					eventConfirmationInput = false;
					showEventConfirmation = true;
					eventConfirmationInputOptions = [];

					eventConfirmationTitle = data.title;
					eventConfirmationMessage = data.message;
				} else if (type === 'execute') {
					eventCallback = cb;

					try {
						// Use Function constructor to evaluate code in a safer way
						const asyncFunction = new Function(`return (async () => { ${data.code} })()`);
						const result = await asyncFunction(); // Await the result of the async function

						if (cb) {
							cb(result);
						}
					} catch (error) {
						console.error('Error executing code:', error);
					}
				} else if (type === 'input') {
					eventCallback = cb;

					eventConfirmationInput = true;
					showEventConfirmation = true;

					eventConfirmationTitle = data.title;
					eventConfirmationMessage = data.message;
					eventConfirmationInputPlaceholder = data.placeholder;
					eventConfirmationInputValue = data?.value ?? '';
					eventConfirmationInputType = data?.input?.type ?? data?.type ?? '';
					eventConfirmationInputOptions = data?.input?.options ?? data?.options ?? [];
				} else if (type === 'request:user_input') {
					eventCallback = cb;
					askUserQuestions = data?.questions ?? [];
					askUserAllowOther = data?.allow_other ?? true;
					askUserTimeoutMs =
						typeof data?.timeout_ms === 'number' && data.timeout_ms > 0 ? data.timeout_ms : null;
					showAskUserDialog = true;
				} else if (type.startsWith('terminal:')) {
					terminalEventHandler(type, data);
				} else if (type === 'subagent') {
					// [Gradient] Live SubAgent stream from the agent runner
					// (bezwaar parent + capability subagents). The
					// payload is one of four phases — start / token / step /
					// done — keyed by agent_id and grouped by
					// parallel_group_id. SubAgentGroup.svelte folds the flat
					// list into per-group card view-models via
					// reduceSubAgents. Non-bezwaar agents never emit these
					// events so message.subagents stays undefined.
					if (message?.subagents) {
						message.subagents.push(data);
					} else {
						message.subagents = [data];
					}
					message.subagents = message.subagents;
				}

				history.messages[event.message_id] = message;
			}
		} else {
			// Non-active chat completion: queue stays in the global store.
			// navigateHandler will process it when the user returns to that chat.
		}
	};

	const onMessageHandler = async (event: {
		origin: string;
		source: unknown;
		data: { type: string; text?: string; toolId?: string; error?: string | null };
	}) => {
		const isSameOrigin = event.origin === window.origin;
		const type = event.data?.type;

		// Prompt-driving types are trusted only same-origin, from our own embed iframes
		// (opaque srcdoc origin, submission still confirmed below) or via explicit opt-in.
		const promptTypes = ['input:prompt', 'input:prompt:submit', 'action:submit'];
		const isOwnEmbed = isEmbedWindow(event.source);
		const isTrusted =
			isSameOrigin || isOwnEmbed || ($settings?.iframeSandboxAllowSameOrigin ?? false);

		// Non-prompt message types are always restricted to same-origin only.
		if (!isSameOrigin && !promptTypes.includes(type)) {
			return;
		}

		// Prompt types from an untrusted cross-origin source are silently dropped.
		if (promptTypes.includes(type) && !isTrusted) {
			return;
		}

		if (type === 'action:submit') {
			// [Gradient] GRA-219: never log embedded prompt or document text.

			if (prompt !== '') {
				if (isSameOrigin) {
					await tick();
					submitHandler(prompt);
				} else {
					eventConfirmationInput = false;
					eventConfirmationTitle = $i18n.t('Confirm Prompt from Embed');
					eventConfirmationMessage = prompt;
					eventCallback = async (confirmed: boolean) => {
						if (confirmed) {
							await tick();
							submitHandler(prompt);
						}
					};
					showEventConfirmation = true;
				}
			}
		}

		if (type === 'input:prompt') {
			// [Gradient] GRA-219: never log embedded prompt or document text.

			const inputElement = document.getElementById('chat-input');

			if (inputElement) {
				messageInput?.setText(event.data.text);
				messageInput?.focus({ preventScroll: true });
			}
		}

		if (type === 'input:prompt:submit') {
			// [Gradient] GRA-219: never log embedded prompt or document text.

			if (event.data.text !== '') {
				if (isSameOrigin) {
					await tick();
					submitHandler(event.data.text);
				} else {
					eventConfirmationInput = false;
					eventConfirmationTitle = $i18n.t('Confirm Prompt from Embed');
					eventConfirmationMessage = event.data.text;
					eventCallback = async (confirmed: boolean) => {
						if (confirmed) {
							await tick();
							submitHandler(event.data.text);
						}
					};
					showEventConfirmation = true;
				}
			}
		}
	};

	const savedModelIds = async () => {
		if (
			$selectedFolder &&
			selectedModels.filter((modelId) => modelId !== '').length > 0 &&
			!equal($selectedFolder?.data?.model_ids, selectedModels)
		) {
			const res = await updateFolderById(localStorage.token, $selectedFolder.id, {
				data: {
					model_ids: selectedModels
				}
			});
		}
	};

	$: if (selectedModels !== null) {
		savedModelIds();
	}

	const stopAudio = () => {
		try {
			speechSynthesis.cancel();
			$audioQueue?.stop();
		} catch {}
	};

	const hasPendingAssistantLeaf = (messageId: string | null = null) =>
		(messageId ? [history.messages[messageId]] : Object.values(history.messages)).some(
			(message: any) =>
				message?.role === 'assistant' && !message.done && (message.childrenIds?.length ?? 0) === 0
		);

	const handleSocketConnect = async () => {
		// Gate on $chatId, not chatIdProp: chats started from the home page keep an empty chatIdProp
		if (!$chatId || $temporaryChatEnabled) {
			return;
		}

		if (!hasPendingAssistantLeaf()) {
			return;
		}

		const pendingTaskIds = await getTaskIdsByChatId(localStorage.token, $chatId)
			.then((res) => res?.task_ids ?? [])
			.catch(() => null);

		if (pendingTaskIds?.length === 0) {
			await loadChat();
		}
	};

	onMount(() => {
		loading = true;
		window.addEventListener('message', onMessageHandler);
		$socket?.on('events', chatEventHandler);
		$socket?.on('file:status', fileStatusHandler);
		$socket?.on('connect', handleSocketConnect);

		$audioQueue?.destroy();

		const audioQueueInstance = new AudioQueue(document.getElementById('audioElement'));
		audioQueue.set(audioQueueInstance);

		// Restore direct terminal enabled states based on persisted selectedTerminalId
		if ($settings?.terminalServers?.length) {
			settings.set({
				...$settings,
				terminalServers: ($settings.terminalServers ?? []).map((s) => ({
					...s,
					enabled: $selectedTerminalId !== null && s.url === $selectedTerminalId
				}))
			});
		}

		const pageSubscribe = page.subscribe(async (p) => {
			if (p.url.pathname === '/' || p.url.pathname.startsWith('/folders/')) {
				await tick();
				initNewChat();
			}

			stopAudio();
		});

		const showControlsSubscribe = showControls.subscribe((value) => {
			if (!value) {
				showCallOverlay.set(false);
				showArtifacts.set(false);
				showEmbeds.set(false);
			}
		});

		const selectedFolderSubscribe = selectedFolder.subscribe(async (folder) => {
			await tick();
			if (folder?.data?.model_ids && !equal(selectedModels, folder.data.model_ids)) {
				// [Gradient] Folder updates cannot replace a saved chat's assistant.
				selectedModels = reconcileFolderSelection(
					folder.data.model_ids,
					!history?.currentId,
					$page.url.searchParams.get('assistant')
				);
			}
		});

		const storageChatInput = sessionStorage.getItem(
			`chat-input${chatIdProp ? `-${chatIdProp}` : ''}`
		);

		const submitPromptSignalSubscribe = submitPromptSignal.subscribe((sig) => {
			if (!sig?.text) return;
			submitPromptSignal.set(null);
			submitPrompt(sig.text);
		});

		const init = async () => {
			if (!chatIdProp) {
				loading = false;
				await tick();
			}

			if (storageChatInput) {
				prompt = '';
				messageInput?.setText('');

				files = [];

				await restoreChatInput(storageChatInput);
			}

			messageInput?.focus({ preventScroll: true });
		};
		init();

		return () => {
			try {
				clearTimeout(saveControlsTimer);
				saveControls();
				if (!$config?.features?.enable_v2_threads && chatIdProp && !$temporaryChatEnabled) {
					updateLastReadAt(chatIdProp);
				}
				pageSubscribe();
				showControlsSubscribe();
				selectedFolderSubscribe();
				submitPromptSignalSubscribe();

				// Clear the selected chat when leaving the chat surface (e.g. navigating
				// to the admin panel), otherwise the previously-viewed chat stays selected
				// in the sidebar and deleting/archiving it wrongly navigates away.
				chatId.set('');
				chatTitle.set('');

				window.removeEventListener('message', onMessageHandler);
				$socket?.off('events', chatEventHandler);
				$socket?.off('file:status', fileStatusHandler);
				$socket?.off('connect', handleSocketConnect);
				dismissContextCompactionToast();
				audioQueueInstance?.destroy();
				audioQueue.set(null);
			} catch (e) {
				console.error(e);
			}
		};
	});

	// File upload functions

	const uploadGoogleDriveFile = async (fileData) => {
		// Validate input
		if (!fileData?.id || !fileData?.name || !fileData?.url || !fileData?.headers?.Authorization) {
			throw new Error('Invalid file data provided');
		}

		const tempItemId = uuidv4();
		const fileItem = {
			type: 'file',
			file: '',
			id: null,
			url: fileData.url,
			name: fileData.name,
			collection_name: '',
			status: 'uploading',
			error: '',
			itemId: tempItemId,
			size: 0
		};

		try {
			files = [...files, fileItem];

			// Configure fetch options with proper headers
			const fetchOptions = {
				headers: {
					Authorization: fileData.headers.Authorization,
					Accept: '*/*'
				},
				method: 'GET'
			};

			// Attempt to fetch the file
			const fileResponse = await fetch(fileData.url, fetchOptions);

			if (!fileResponse.ok) {
				const errorText = await fileResponse.text();
				throw new Error(`Failed to fetch file (${fileResponse.status}): ${errorText}`);
			}

			// Get content type from response
			const contentType = fileResponse.headers.get('content-type') || 'application/octet-stream';

			// Convert response to blob
			const fileBlob = await fileResponse.blob();

			if (fileBlob.size === 0) {
				throw new Error('Retrieved file is empty');
			}

			// Create File object with proper MIME type
			const file = new File([fileBlob], fileData.name, {
				type: fileBlob.type || contentType
			});

			if (file.size === 0) {
				throw new Error('Created file is empty');
			}

			// If the file is an audio file, provide the language for STT.
			let metadata = null;
			if (
				(file.type.startsWith('audio/') || file.type.startsWith('video/')) &&
				$settings?.audio?.stt?.language
			) {
				metadata = {
					language: $settings?.audio?.stt?.language
				};
			}

			// Upload file to server
			const uploadedFile = await uploadFile(localStorage.token, file, metadata);

			if (!uploadedFile) {
				throw new Error('Server returned null response for file upload');
			}

			// Update file item with upload results
			fileItem.status = 'uploaded';
			fileItem.file = uploadedFile;
			fileItem.id = uploadedFile.id;
			fileItem.size = file.size;
			fileItem.collection_name = uploadedFile?.meta?.collection_name;
			fileItem.url = `${uploadedFile.id}`;

			files = files;
			toast.success($i18n.t('File uploaded successfully'));
		} catch (e) {
			console.error('Error uploading file:', e);
			fileItem.status = 'error';
			fileItem.error = e.message || `${e}`;
			files = files.filter((f) => f.itemId !== tempItemId);
			toast.error(
				$i18n.t('Error uploading file: {{error}}', {
					error: e.message || 'Unknown error'
				})
			);
		}
	};

	const uploadWeb = async (urls) => {
		if (!($user?.permissions?.chat?.web_upload ?? true)) {
			toast.error($i18n.t('You do not have permission to upload web content.'));
			return;
		}

		if (!Array.isArray(urls)) {
			urls = [urls];
		}

		// [Gradient] On agent-routed deployments a plain web page is handed to
		// the agent as-is and read live by its `fetch_url` tool, instead of being
		// ingested into a Weaviate collection the agent cannot see (GRA-222).
		// YouTube links and document URLs keep the ingest path — see
		// `routeWebAttachment` for why.
		const agentRouted = isAgentRouted();

		// Create file items first
		const fileItems = urls.map((url) => {
			if (routeWebAttachment(url, agentRouted) === 'agent') {
				// The URL itself is the attachment — there is nothing to upload,
				// so the item is complete the moment it is created.
				return {
					type: 'url',
					name: url,
					status: 'uploaded',
					context: 'full',
					url,
					error: ''
				};
			}
			return {
				type: 'text',
				name: url,
				collection_name: '',
				status: 'uploading',
				context: 'full',
				url,
				error: ''
			};
		});

		// Display all items at once
		files = [...files, ...fileItems];

		for (const fileItem of fileItems) {
			if (fileItem.type === 'url') {
				continue;
			}
			try {
				const res = await processUrl(localStorage.token, fileItem.url);

				if (res) {
					const uploadedFile = res.file;
					fileItem.status = 'uploaded';
					fileItem.name = res.name ?? fileItem.name;
					fileItem.collection_name = res.collection_name;

					if (res.type === 'image' && uploadedFile) {
						fileItem.type = 'image';
						fileItem.file = uploadedFile;
						fileItem.id = uploadedFile.id;
						fileItem.url = `${uploadedFile.id}`;
						fileItem.content_type = uploadedFile.meta?.content_type;
						fileItem.size = uploadedFile.meta?.size;
					} else if (res.type === 'file' && uploadedFile) {
						fileItem.type = 'file';
						fileItem.file = uploadedFile;
						fileItem.id = uploadedFile.id;
						fileItem.url = `${uploadedFile.id}`;
						fileItem.content_type = uploadedFile.meta?.content_type;
						fileItem.size = uploadedFile.meta?.size;
						fileItem.collection_name =
							res.collection_name ??
							uploadedFile.meta?.collection_name ??
							uploadedFile.collection_name;
					} else {
						fileItem.type = 'text';
						fileItem.file = {
							data: {
								content: res.content
							},
							meta: {
								name: res.name ?? fileItem.name,
								source: res.url ?? fileItem.url
							}
						};
					}
				}

				files = [...files];
			} catch (e) {
				fileItem.status = 'error';
				fileItem.error = `${e}`;
				files = files.filter((f) => f.url !== fileItem.url);
				toast.error(`${e}`);
			}
		}

		await onUpdate();
	};

	const onUpdate = async ({ file }: { file?: any } = {}) => {
		if (file?.itemId) {
			chatRequestQueues.update((q) => ({
				...q,
				[$chatId]: applyUploadResult(q[$chatId] ?? [], file)
			}));
		}

		await processNextInQueue($chatId);
	};

	const onUpload = async (event) => {
		const { type, data } = event;

		if (type === 'google-drive') {
			await uploadGoogleDriveFile(data);
		} else if (type === 'web') {
			await uploadWeb(data);
		}
	};

	const onHistoryChange = (history) => {
		if (history) {
			clearTimeout(contentsRAF);
			contentsRAF = setTimeout(() => {
				getContents();
				getDocuments();
				contentsRAF = null;
			}, 0);
		} else {
			artifactContents.set([]);
			documentContents.set([]);
			requestedWorkspaceFile.set(null);
		}
	};

	$: onHistoryChange(history);

	const dispatchCallOverlayAudio = (message, final = false) => {
		if (!$showCallOverlay) {
			return;
		}

		const ttsSplitOn = $config?.audio?.tts?.split_on ?? 'punctuation';
		const messageContentParts = getMessageContentParts(
			removeAllDetails(getOutputText(message?.output) || (message?.content ?? '')),
			ttsSplitOn
		);

		const sentContentPartCount = message.ttsSentContentPartCount ?? 0;
		const nextContentParts = (final ? messageContentParts : messageContentParts.slice(0, -1)).slice(
			sentContentPartCount
		);
		const pendingContentPartIndex = nextContentParts.findIndex(
			(content) =>
				!final &&
				ttsSplitOn === 'punctuation' &&
				(content.split(/\s+/).length < 4 || content.length < 50)
		);
		const dispatchContentParts =
			pendingContentPartIndex === -1
				? nextContentParts
				: nextContentParts.slice(0, pendingContentPartIndex);

		dispatchContentParts.forEach((content) => {
			eventTarget.dispatchEvent(
				new CustomEvent('chat', {
					detail: {
						id: message.id,
						content
					}
				})
			);
		});
		message.ttsSentContentPartCount = sentContentPartCount + dispatchContentParts.length;
	};

	const getContents = () => {
		const messages = history ? createMessagesList(history, history.currentId) : [];
		let contents = [];
		messages.forEach((message) => {
			if (message?.role !== 'user') {
				const messageContent =
					getOutputText(message?.output) || removeAllDetails(message?.content ?? '');
				if (!messageContent.trim()) {
					return;
				}

				const { codeBlocks: codeBlocks, htmlGroups: htmlGroups } =
					getCodeBlockContents(messageContent);

				if (htmlGroups && htmlGroups.length > 0) {
					htmlGroups.forEach((group) => {
						const renderedContent = `
                        <!DOCTYPE html>
                        <html lang="en">
                        <head>
                            <meta charset="UTF-8">
                            <meta name="viewport" content="width=device-width, initial-scale=1.0">
							<${''}style>
								body {
									background-color: white; /* Ensure the iframe has a white background */
								}

								${group.css}
							</${''}style>
                        </head>
                        <body>
                            ${group.html}

							<${''}script>
                            	${group.js}
							</${''}script>
                        </body>
                        </html>
                    `;
						contents = [...contents, { type: 'iframe', content: renderedContent }];
					});
				} else {
					// Check for SVG content
					for (const block of codeBlocks) {
						if (block.lang === 'svg' || (block.lang === 'xml' && block.code.includes('<svg'))) {
							contents = [...contents, { type: 'svg', content: block.code }];
						}
					}
				}
			}
		});

		artifactContents.set(contents);
	};

	const getDocuments = () => {
		const messages = history ? createMessagesList(history, history.currentId) : [];
		let docs = [];
		messages.forEach((message) => {
			if (message?.role !== 'user') {
				// [Gradient] Document Writer: content is persisted empty since
				// v0.10.2 — fall back to the output items, which getOutputText()
				// serializes into the same <details type="document"> blocks.
				// Content-baked documents (pre-refactor chats) still win.
				const messageDone = message?.done !== false;
				const found = extractDocumentsFromMessage(message?.content ?? '', messageDone);
				const documents = found.length
					? found
					: extractDocumentsFromMessage(getOutputText(message?.output), messageDone);
				if (documents.length > 0) {
					const sources = message?.sources ?? [];
					docs = [
						...docs,
						...documents.map((doc) => ({
							...doc,
							sources,
							messageId: message.id
						}))
					];
				}
				// [Gradient] Workspace files an agent delivered open in the same panel.
				const delivered = (message?.files ?? []).filter(isDeliveredFile);
				docs = [
					...docs,
					...delivered.map((file) => ({
						title: deliveredFileName(file),
						content: '',
						format: 'markdown' as const,
						done: true,
						file,
						messageId: message.id
					}))
				];
			}
		});
		documentContents.set(docs);
	};

	//////////////////////////
	// Web functions
	//////////////////////////

	const openCallOverlay = () => {
		// [Gradient] Tenant gate; covers the ?call=true URL and the desktop call shortcut.
		if (!hasFeatureAccess('voice_call', $user, 'chat.call')) return;
		setTimeout(() => {
			showCallOverlay.set(true);
			showControls.set(true);
		}, 0);
	};

	const initNewChat = async () => {
		assistantDefaultModelBlocked.set(false);
		prefetchLiveGrants();
		// [Gradient] Reset the loaded chat so stale meta (e.g. agent_id from
		// the previous chat) doesn't bleed into the empty-state Navbar.
		chat = null;
		threadPage = null;
		threadVersions = [];

		resetWebSearchConfirmation();

		// Mark the outgoing chat as read before resetting; in-place created chats
		// keep chatIdProp undefined, so navigateHandler never marks them read.
		if (!$config?.features?.enable_v2_threads && $chatId && !$temporaryChatEnabled) {
			updateLastReadAt($chatId);
		}

		if ($user?.permissions?.chat?.temporary_enforced) {
			await temporaryChatEnabled.set(true);
		}

		if ($settings?.temporaryChatByDefault ?? false) {
			if ($temporaryChatEnabled === false) {
				await temporaryChatEnabled.set(true);
			} else if ($temporaryChatEnabled === null) {
				// if set to null set to false; refer to temp chat toggle click handler
				await temporaryChatEnabled.set(false);
			}
		}

		if ($config?.features?.enable_v2_threads || !$user?.permissions?.chat?.temporary) {
			await temporaryChatEnabled.set(false);
		}

		// [Gradient] Retain legacy assistant candidates until the split normalizer below.
		const availableModels = $rawModels
			.filter((m) => !(m?.info?.meta?.hidden ?? false))
			.map((m) => m.id);

		const defaultModels = $config?.default_models ? $config?.default_models.split(',') : [];

		const openModelSelectorWithSearch = async (modelId: string) => {
			const modelSelectorButton = document.getElementById('model-selector-model-button');
			modelSelectorButton?.click();

			await tick();

			const modelSelectorInput = document.getElementById(
				'model-search-input'
			) as HTMLInputElement | null;
			if (modelSelectorInput) {
				modelSelectorInput.focus();
				modelSelectorInput.value = modelId;
				modelSelectorInput.dispatchEvent(new Event('input', { bubbles: true }));
			}
		};

		if ($page.url.searchParams.get('models') || $page.url.searchParams.get('model')) {
			const urlModels = (
				$page.url.searchParams.get('models') ||
				$page.url.searchParams.get('model') ||
				''
			)?.split(',');

			if (urlModels.length === 1) {
				if (!$models.find((m) => m.id === urlModels[0])) {
					// Model not found; open model selector and prefill
					await openModelSelectorWithSearch(urlModels[0]);
				} else {
					// Model found; set it as selected
					selectedModels = urlModels;
				}
			} else {
				// Multiple models; set as selected
				selectedModels = urlModels;
			}

			// Unavailable models filtering
			selectedModels = selectedModels.filter((modelId) =>
				$models.map((m) => m.id).includes(modelId)
			);
		} else {
			if ($selectedFolder?.data?.model_ids) {
				// Set from folder model IDs
				selectedModels = $selectedFolder?.data?.model_ids;
			} else {
				if (sessionStorage.selectedModels) {
					// Set from session storage (temporary selection)
					selectedModels = JSON.parse(sessionStorage.selectedModels);
					sessionStorage.removeItem('selectedModels');
				} else if ($settings?.models) {
					// Set from user settings
					selectedModels = $settings?.models;
				} else if (defaultModels && defaultModels.length > 0) {
					// Set from default models
					selectedModels = defaultModels;
				}
			}

			// Unavailable & hidden models filtering
			selectedModels = selectedModels.filter((modelId) => availableModels.includes(modelId));
		}

		// Ensure at least one model is selected
		if (selectedModels.length === 0 || (selectedModels.length === 1 && selectedModels[0] === '')) {
			if (availableModels.length > 0) {
				if (defaultModels && defaultModels.length > 0) {
					selectedModels = defaultModels.filter((modelId) => availableModels.includes(modelId));
				}

				if (
					selectedModels.length === 0 ||
					(selectedModels.length === 1 && selectedModels[0] === '')
				) {
					// Only fall back to first available model if default models didn't resolve
					// [Gradient] First available LLM only.
					selectedModels = [getAvailableModelIds().at(0) ?? ''];
				}
			} else {
				selectedModels = [''];
			}
		}

		// [Gradient] Split URL, folder, session, user and admin defaults before any await/reconciler.
		selectedModels = reconcileAssistantSelection(
			selectedModels,
			$page.url.searchParams.get('assistant')
		);
		const assistantDefault = assistantDefaultLLMId($rawModels, $activeAssistant, {
			emptyChat: true,
			explicitModel: urlChoosesLLM($page.url.searchParams, $rawModels),
			selectionLocked: false
		});
		if (assistantDefault) selectedModels = [assistantDefault];

		await showControls.set(false);
		await showCallOverlay.set(false);
		await showArtifacts.set(false);
		await showDocument.set(false);
		documentContents.set([]);
		requestedWorkspaceFile.set(null);

		if (!embedded && $page.url.pathname.includes('/c/')) {
			window.history.replaceState(window.history.state, '', `/`);
		}

		autoScroll = true;

		composerInitialized = false;
		await setDefaults(true);
		await restoreChatInput(sessionStorage.getItem('chat-input'));
		await chatId.set('');
		await chatTitle.set('');

		history = {
			messages: {},
			currentId: null
		};

		chatFiles = [];
		params = {};
		chatVariables = {};
		taskIds = null;
		chatTasks = [];

		if ($page.url.searchParams.get('youtube')) {
			await uploadWeb(`https://www.youtube.com/watch?v=${$page.url.searchParams.get('youtube')}`);
		}

		if ($page.url.searchParams.get('load-url')) {
			await uploadWeb($page.url.searchParams.get('load-url'));
		}

		if ($page.url.searchParams.get('web-search') === 'true') {
			webSearchEnabled = true;
		}

		if ($page.url.searchParams.get('image-generation') === 'true') {
			imageGenerationEnabled = true;
		}

		if ($page.url.searchParams.get('code-interpreter') === 'true') {
			codeInterpreterEnabled = true;
		}

		const writerParam = $page.url.searchParams.get('document-writer');
		if (writerParam !== null) {
			documentWriterEnabled = ['true', 'auto', 'required'].includes(writerParam);
		}

		if ($page.url.searchParams.get('workspace') === 'true') workspaceEnabled = true;

		if ($page.url.searchParams.get('tools')) {
			selectedToolIds = $page.url.searchParams
				.get('tools')
				?.split(',')
				.map((id) => id.trim())
				.filter((id) => id);
		} else if ($page.url.searchParams.get('tool-ids')) {
			selectedToolIds = $page.url.searchParams
				.get('tool-ids')
				?.split(',')
				.map((id) => id.trim())
				.filter((id) => id);
		}

		// Restore tool selection after OAuth redirect
		const pendingToolId = sessionStorage.getItem('pendingOAuthToolId');
		if (pendingToolId) {
			sessionStorage.removeItem('pendingOAuthToolId');
			if (!selectedToolIds.includes(pendingToolId)) {
				selectedToolIds = [...selectedToolIds, pendingToolId];
			}
		}

		if ($page.url.searchParams.get('call') === 'true') {
			openCallOverlay();
		}

		// Consume one-shot desktop event (e.g. Spotlight query, call shortcut)
		if ($desktopEvent) {
			const event = $desktopEvent;
			desktopEvent.set(null);

			if (event.type === 'call') {
				openCallOverlay();
			} else if (event.type === 'query') {
				const query = event.data?.query;
				const eventFiles = event.data?.files;

				// Attach screenshot images from desktop (e.g. Spotlight region capture)
				if (eventFiles?.length) {
					for (const ef of eventFiles) {
						files = [
							...files,
							{
								type: 'image',
								url: ef.dataUrl,
								name: ef.name
							}
						];
					}
				}

				if (query || eventFiles?.length) {
					if (query) {
						messageInput?.setText(query);
					}
					await tick();
					submitHandler(query || '');
				}
			}
		} else if ($page.url.searchParams.get('q')) {
			const q = $page.url.searchParams.get('q') ?? '';
			messageInput?.setText(q);

			if (q) {
				if (($page.url.searchParams.get('submit') ?? 'true') === 'true') {
					await tick();
					submitHandler(q);
				}
			}
		}

		selectedModels = selectedModels.map((modelId) =>
			$models.map((m) => m.id).includes(modelId) ? modelId : ''
		);

		await tick();
		messageInput?.focus({ preventScroll: true });
	};

	const loadThreadProjection = async (
		id: string,
		before = '',
		version = '',
		current = false
	): Promise<ProjectionPage> => {
		const page = await getChatById(
			localStorage.token,
			id,
			before,
			version,
			current,
			!before && !version && current
		);
		return extendProjectionToTurn(page, (cursor) =>
			getChatById(localStorage.token, id, cursor, page.thread_id)
		);
	};

	const captureThreadAnchor = (projected: ReturnType<typeof buildThreadHistory>) => {
		const container = messagesContainerElement;
		if (!container) return null;
		const viewport = container.getBoundingClientRect();
		const previous = createMessagesList(history, history.currentId);
		const next = createMessagesList(projected, projected.currentId);
		for (const [index, message] of previous.entries()) {
			const element = document.getElementById(`message-${message.id}`);
			if (!element || !container.contains(element)) continue;
			const rect = element.getBoundingClientRect();
			if (rect.bottom <= viewport.top || rect.top >= viewport.bottom) continue;
			// Live messages use local UUIDs; the projection replaces these with position IDs.
			const target = projected.messages[message.id] ?? next[next.length - previous.length + index];
			return target?.role === message.role
				? { id: target.id, offset: rect.top - viewport.top }
				: null;
		}
		return null;
	};

	const replaceThreadProjection = async (page: ProjectionPage) => {
		const projected = buildThreadHistory(page, threadVersions);
		const previous = createMessagesList(history, history.currentId);
		const next = createMessagesList(projected, projected.currentId);
		for (let index = 1; index <= Math.min(previous.length, next.length); index++) {
			const old = previous.at(-index);
			const message = next.at(-index);
			if (
				old.role === 'assistant' &&
				message.role === 'assistant' &&
				typeof message.content === 'string'
			)
				message.content = retainReasoningTiming(message.content, old.content ?? '');
		}
		if (equal(history, projected)) return;
		const container = messagesContainerElement;
		const wasAutoScroll = autoScroll;
		const anchor = wasAutoScroll ? null : captureThreadAnchor(projected);
		history = projected;
		await tick();
		let restoredTop: number | null = null;
		// Wait for Messages' rAF rebuild, then settle content-visibility layout across frames.
		for (let frame = 0; frame < 3; frame++) {
			await new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));
			await tick();
			if (threadPage?.thread_id !== page.thread_id || generationController || history !== projected)
				return;
			if (!container || container !== messagesContainerElement) return;
			// Leave a reader's scroll alone if they move during the settling frames.
			if (restoredTop !== null && Math.abs(container.scrollTop - restoredTop) >= 2) return;
			if (wasAutoScroll) {
				container.scrollTop = container.scrollHeight;
			} else if (anchor) {
				const element = document.getElementById(`message-${anchor.id}`);
				if (element && container.contains(element)) {
					container.scrollTop +=
						element.getBoundingClientRect().top -
						container.getBoundingClientRect().top -
						anchor.offset;
				}
			}
			followScrollTop = container.scrollTop;
			restoredTop = container.scrollTop;
			autoScroll = wasAutoScroll;
		}
	};

	const refreshThreadProjection = (id: string) => {
		clearTimeout(threadRefreshTimer);
		threadRefreshTimer = setTimeout(async () => {
			if ($chatId !== id || !$config?.features?.enable_v2_threads) return;
			if (generationController || document.visibilityState === 'hidden') {
				refreshThreadProjection(id);
				return;
			}
			try {
				const viewed = threadPage?.thread_id;
				let page = await loadThreadProjection(id, '', viewed ?? '', !viewed);
				if ($chatId !== id || generationController || threadPage?.thread_id !== viewed) return;
				// Keep older turns the reader has already loaded in this generation.
				if (
					threadPage?.thread_id === page.thread_id &&
					threadPage.generation === page.generation &&
					(threadPage.messages[0]?.position ?? Infinity) < (page.messages[0]?.position ?? Infinity)
				) {
					page = mergeProjection(page, threadPage);
				}
				threadPage = page;
				await replaceThreadProjection(page);
				if ($chatId !== id || generationController) return;
				chatTitle.set(page.title ?? $i18n.t('New Chat'));
				tags = page.tags.map((name) => ({ name }));
				const last = history.currentId ? history.messages[history.currentId] : null;
				if (!last || last.role !== 'assistant' || !last.done) refreshThreadProjection(id);
				else if (!last.error && !$temporaryChatEnabled) updateLastReadAt(id);
			} catch (error) {
				toast.error($i18n.t(`${error}`));
			}
		}, 1000);
	};

	const loadChat = async (opening = false) => {
		assistantDefaultModelBlocked.set(true);
		// [Gradient] Retain tri-state loading and abort before any stale result is applied.
		const targetId = chatIdProp || $chatId;
		const sameChat = chat?.id === targetId;
		// [Gradient] A reload of the open chat (after a turn, a retry, a reconnect) keeps the Workspace switch as
		// the user left it. Opening a chat restores its stored state; one saved before the switch was stored starts
		// as its assistant does.
		const restoreWorkspace = (features: Record<string, unknown> | null | undefined) => {
			if (opening || !sameChat) {
				workspaceEnabled =
					typeof features?.workspace === 'boolean'
						? features.workspace
						: ($activeAssistant?.info?.meta?.defaultFeatureIds ?? []).includes('workspace');
			}
			lastSavedWorkspace = workspaceEnabled;
		};
		const isStaleLoad = () => (chatIdProp || $chatId) !== targetId;
		noteChatDebug('loadChat start');
		// chatIdProp is empty for chats started from the home page (URL set via replaceState)
		chatId.set(targetId);
		noteChatDebug('loadChat set active chat id');

		if ($temporaryChatEnabled) {
			noteChatDebug('loadChat disabling temporary chat');
			temporaryChatEnabled.set(false);
		}

		const loadedChat = await (
			$config?.features?.enable_v2_threads
				? loadThreadProjection(targetId, '', '', true)
				: getChatById(localStorage.token, targetId)
		).catch(() => null);
		if (isStaleLoad()) return 'aborted';
		if (!loadedChat) {
			if (!embedded) await goto('/');
			return 'not_found';
		}
		if ($config?.features?.enable_v2_threads) {
			const owned = loadedChat.preferences !== null;
			threadVersions = loadedChat.versions ?? [];
			if (isStaleLoad()) return 'aborted';
			threadPage = loadedChat;
			const projected = buildThreadHistory(threadPage!, threadVersions);
			history = projected;
			chat = { id: targetId, title: threadPage!.title, readonly: !owned };
			const preferences = threadPage!.preferences as { features?: Record<string, unknown> } | null;
			savedThreadFeatures = preferences?.features
				? { id: targetId, features: preferences.features }
				: null;
			restoreComposerPreferences(
				composerFromFeatures(
					preferences?.features,
					composerPreferences(composerUserDefaults($settings.composerTools))
				)
			);
			lastSavedFeatures = JSON.stringify(currentComposerPreferences());
			restoreWorkspace(preferences?.features);
			tags = threadPage!.tags.map((name) => ({ name }));
			chatTitle.set(threadPage!.title ?? $i18n.t('New Chat'));
			const model = Object.values(projected.messages)
				.reverse()
				.find((m) => m.model)?.model;
			selectedModels = normalizeSelectedModels(
				typeof model === 'string' ? [model] : selectedModels
			);
			return 'loaded';
		}
		chat = loadedChat;

		if (chat) {
			const loadedTags = await getTagsById(localStorage.token, targetId).catch(() => []);
			if (isStaleLoad()) return 'aborted';
			tags = loadedTags;

			const chatContent = chat.chat;
			chatVariables = chat?.variables ?? {};

			if (chatContent) {
				noteChatDebug('chat payload found', {
					models: chatContent?.models,
					hasHistory: !!chatContent?.history,
					messageCount: Object.keys(chatContent?.history?.messages ?? {}).length
				});

				selectedModels =
					(chatContent?.models ?? undefined) !== undefined
						? chatContent.models
						: [chatContent.models ?? ''];

				// [Gradient] Saved binding wins over URL and pre-split saved model ids.
				selectedModels = reconcileAssistantSelection(
					selectedModels,
					$page.url.searchParams.get('assistant'),
					chat?.meta?.assistant_id
				);

				if (!($user?.permissions?.chat?.multiple_models ?? true)) {
					selectedModels = selectedModels.length > 0 ? [selectedModels[0]] : [''];
				}
				if (
					selectedModels.length === 0 ||
					(selectedModels.length === 1 && selectedModels[0] === '')
				) {
					selectedModels = normalizeSelectedModels(selectedModels);
					noteChatDebug('normalized empty selected models after load', { selectedModels });
				}

				oldSelectedModelIds = structuredClone(selectedModels);

				history =
					(chatContent?.history ?? undefined) !== undefined
						? chatContent.history
						: convertMessagesToHistory(chatContent.messages);
				if (chat?.current_message_id && history?.messages?.[chat.current_message_id]) {
					history.currentId = chat.current_message_id;
				}

				// Sanitize history: repair orphaned references and structurally-malformed
				// nodes from failed regenerations (#24424, #24157, #20474)
				sanitizeHistory(history);
				if (history.currentId && !history.messages[history.currentId]) {
					const messageIds = Object.keys(history.messages);
					let lastMessageId = null;
					for (const messageId of messageIds) {
						const message = history.messages[messageId];
						if (
							(message.childrenIds ?? []).length === 0 &&
							(!lastMessageId ||
								(message.timestamp ?? 0) > (history.messages[lastMessageId].timestamp ?? 0))
						) {
							lastMessageId = messageId;
						}
					}
					history.currentId = lastMessageId ?? messageIds[0] ?? null;
				}

				chatTitle.set(chatContent.title);

				params = structuredClone(chatContent?.params ?? {});
				delete params.note_id;
				chatFiles = structuredClone(chatContent?.files ?? []);

				restoreComposerPreferences(
					composerFromFeatures(
						chatContent?.features,
						composerPreferences(composerUserDefaults($settings.composerTools))
					)
				);
				lastSavedFeatures = JSON.stringify(currentComposerPreferences());
				restoreWorkspace(chatContent?.features);

				// Load tasks from chat-level DB field
				chatTasks = chat?.tasks ?? [];
				serverContextUsage = chat?.context_usage ?? null;

				autoScroll = true;
				await tick();
				if (isStaleLoad()) return 'aborted';

				// Mark all non-current assistant messages as done
				if (history.currentId) {
					for (const message of Object.values(history.messages)) {
						if (
							message &&
							message.role === 'assistant' &&
							message.id !== history.currentId &&
							message.done !== false
						) {
							message.done = true;
						}
					}
				}

				// Reconcile active tasks with message state:
				// If the response is already done, remaining tasks are just background
				// work (follow-ups, title gen) that shouldn't block the input.
				const activeTaskIds = taskIds;
				const currentMessage = history.currentId ? history.messages[history.currentId] : null;
				const pendingTaskIds = await getTaskIdsByChatId(localStorage.token, targetId)
					.then((res) => res?.task_ids ?? [])
					.catch((error) => {
						console.warn('[note-chat] getTaskIdsByChatId failed; continuing without tasks', {
							chatIdProp,
							activeChatId: $chatId,
							error
						});
						return [];
					});
				noteChatDebug('task reconciliation completed', {
					pendingTaskCount: pendingTaskIds.length,
					hasCurrentMessage: !!currentMessage
				});
				if (isStaleLoad() || taskIds !== activeTaskIds) {
					noteChatDebug('task ids changed during load; aborting stale load');
					return 'aborted';
				}
				const responseComplete = currentMessage?.role === 'assistant' && currentMessage?.done;

				if (pendingTaskIds.length > 0 && !responseComplete) {
					taskIds = pendingTaskIds;
				} else {
					taskIds = null;
					// No active tasks and message incomplete → generation was interrupted
					if (
						currentMessage?.role === 'assistant' &&
						!currentMessage.done &&
						!messageHasPendingAskUser(currentMessage)
					) {
						currentMessage.done = true;
					}
				}

				await tick();

				return isStaleLoad() ? 'aborted' : 'loaded';
			} else {
				console.warn('[note-chat] chat response missing chat payload', {
					chatIdProp,
					activeChatId: $chatId
				});
				return 'not_found';
			}
		}
		console.warn('[note-chat] no chat returned from getChatById', {
			chatIdProp,
			activeChatId: $chatId
		});
		return 'not_found';
	};

	let loadingOlderThread = false;
	const loadOlderThread = async () => {
		const current = threadPage;
		const id = $chatId;
		if (!current?.next_cursor || loadingOlderThread) return;
		loadingOlderThread = true;
		try {
			const older = await loadThreadProjection(id, current.next_cursor, current.thread_id);
			if ($chatId !== id || threadPage !== current) return;
			threadPage = mergeProjection(current, older);
			await replaceThreadProjection(threadPage!);
		} catch (error) {
			toast.error($i18n.t(`${error}`));
		} finally {
			loadingOlderThread = false;
		}
	};

	const scrollToBottom = async (behavior = 'auto') => {
		await tick();
		if (messagesContainerElement) {
			messagesContainerElement.scrollTo({
				top: messagesContainerElement.scrollHeight,
				behavior
			});

			// content-visibility: auto causes the initial scrollHeight to be based on
			// estimated sizes (contain-intrinsic-size). After we scroll, previously
			// off-screen messages become visible and the browser resolves their actual
			// heights, which shifts scrollHeight. Re-layouts can cascade across frames
			// (new sizes reveal more content, triggering further size resolution), so
			// we re-scroll across two animation frames to land at the true bottom.
			requestAnimationFrame(() => {
				if (messagesContainerElement) {
					messagesContainerElement.scrollTo({
						top: messagesContainerElement.scrollHeight,
						behavior
					});
					requestAnimationFrame(() => {
						if (messagesContainerElement) {
							messagesContainerElement.scrollTo({
								top: messagesContainerElement.scrollHeight,
								behavior
							});
						}
					});
				}
			});
		}
	};

	const scrollToTop = async () => {
		await messagesRef?.scrollToTop();
	};

	const shouldAutoScrollResponse = () =>
		autoScroll && ($settings?.scrollOnResponseGeneration ?? true);

	let scrollRAF = null;
	let contentsRAF = null;
	const scheduleResponseScrollToBottom = () => {
		if (!shouldAutoScrollResponse()) return;

		if (!scrollRAF) {
			scrollRAF = requestAnimationFrame(async () => {
				scrollRAF = null;
				await tick();
				if (messagesContainerElement && shouldAutoScrollResponse()) {
					messagesContainerElement.scrollTop = messagesContainerElement.scrollHeight;
					followScrollTop = messagesContainerElement.scrollTop;
				}
			});
		}
	};

	// [Gradient] Keep a streaming answer in view. Its text is revealed over animation
	// frames after each delta arrives, so follow the height rather than the events,
	// and keep following briefly after `done` while the reveal catches up.
	const FOLLOW_AFTER_DONE_MS = 600;
	let followRAF: number | null = null;
	let followMessageId: string | null = null;
	// The position this follow last scrolled to: its own scroll events must not turn autoScroll off
	// because the content already grew again by the time they are handled.
	let followScrollTop: number | null = null;
	const handleResponseScroll = () => {
		if (!messagesContainerElement) return;
		isNearTop = messagesContainerElement.scrollTop <= 100;
		if (
			followScrollTop !== null &&
			Math.abs(messagesContainerElement.scrollTop - followScrollTop) < 2
		) {
			return;
		}
		followScrollTop = null;
		autoScroll =
			messagesContainerElement.scrollHeight - messagesContainerElement.scrollTop <=
			messagesContainerElement.clientHeight + 5;
	};
	const followStreamingResponse = (messageId: string) => {
		if (followRAF !== null) {
			if (followMessageId === messageId) return;
			cancelAnimationFrame(followRAF);
		}
		followMessageId = messageId;
		const message = history.messages[messageId];
		let doneAt: number | null = null;
		const step = () => {
			if (!message || history.messages[messageId] !== message) {
				followRAF = null;
				return;
			}
			if (messagesContainerElement && shouldAutoScrollResponse()) {
				const height = messagesContainerElement.scrollHeight;
				if (height - messagesContainerElement.scrollTop > messagesContainerElement.clientHeight) {
					messagesContainerElement.scrollTop = height;
					followScrollTop = messagesContainerElement.scrollTop;
				}
			}
			if (history.messages[messageId]?.done !== false) doneAt ??= performance.now();
			followRAF =
				doneAt === null || performance.now() - doneAt < FOLLOW_AFTER_DONE_MS
					? requestAnimationFrame(step)
					: null;
		};
		followRAF = requestAnimationFrame(step);
	};

	const INTERRUPT_SETTLE_MS = 10_000;
	let processingQueueChats = new Set<string>();
	// [Gradient] Set while a new input interrupts the answer: the stop must not also send the rest of the queue.
	let interrupting = false;

	const processNextInQueue = async (targetChatId: string) => {
		if (interrupting || processingQueueChats.has(targetChatId)) return;

		const queue = $chatRequestQueues[targetChatId];
		if (!queue || queue.length === 0) return;
		const lastMessage = history.currentId ? history.messages[history.currentId] : null;
		if (
			(lastMessage && lastMessage.role === 'assistant' && !lastMessage.done) ||
			queue.some((m) => isAwaitingUpload(m.files)) ||
			// [Claude] A queued message waits until the agent's question is answered (decision 68).
			waitingQuestion(history)
		) {
			return;
		}

		processingQueueChats.add(targetChatId);
		const queuedMessages = [...queue];
		const queuedMessageIds = new Set(queuedMessages.map((m) => m.id));
		try {
			const combinedPrompt = queuedMessages.map((m) => m.prompt).join('\n\n');
			const combinedFiles = queuedMessages.flatMap((m) => m.files);

			chatRequestQueues.update((q) => ({
				...q,
				[targetChatId]: (q[targetChatId] ?? []).filter((m) => !queuedMessageIds.has(m.id))
			}));

			await submitPrompt(combinedPrompt, combinedFiles);
		} catch (error) {
			console.error(error);
			chatRequestQueues.update((q) => ({
				...q,
				[targetChatId]: [...queuedMessages, ...(q[targetChatId] ?? [])]
			}));
		} finally {
			processingQueueChats.delete(targetChatId);
		}
	};

	const sendQueuedMessageNow = async (id) => {
		const queue = $chatRequestQueues[$chatId] ?? [];
		const item = queue.find((m) => m.id === id);
		if (!item || (item.files ?? []).some((file) => isPending(file) || file.status === 'error')) {
			return;
		}

		chatRequestQueues.update((q) => ({
			...q,
			[$chatId]: queue.filter((m) => m.id !== id)
		}));
		await interruptResponse();
		await submitPrompt(item.prompt, item.files);
	};

	// [Gradient] Stop the answer for a new input. On the agent route the next turn forks from the stopped
	// message's thread bookmark, which is stored with the cancel, so wait for that before sending.
	const interruptResponse = async () => {
		const answer = (history.currentId ? history.messages[history.currentId] : null) as {
			id: string;
			role: string;
			done?: boolean;
		} | null;
		const settled =
			!$config?.features?.enable_v2_threads &&
			isAgentRouted() &&
			answer?.role === 'assistant' &&
			answer.done !== true
				? expectSettled(answer.id, INTERRUPT_SETTLE_MS)
				: null;
		interrupting = true;
		try {
			await stopResponse(false);
			if (settled && !(await settled)) {
				console.warn('Stopped answer did not settle before the next input', answer?.id);
			}
			await tick();
		} finally {
			interrupting = false;
		}
	};

	const editQueuedMessage = (id) => {
		const queue = $chatRequestQueues[$chatId] ?? [];
		const item = queue.find((m) => m.id === id);
		if (!item) return;

		chatRequestQueues.update((q) => ({
			...q,
			[$chatId]: queue.filter((m) => m.id !== id)
		}));
		files = item.files;
		messageInput?.setText(item.prompt);
	};

	const deleteQueuedMessage = (id) => {
		const queue = $chatRequestQueues[$chatId] ?? [];
		chatRequestQueues.update((q) => ({
			...q,
			[$chatId]: queue.filter((m) => m.id !== id)
		}));
	};

	const chatCompletedHandler = async (_chatId, modelId, responseMessageId, messages) => {
		// Backend handles outlet filters and persistence inline.
		// Just refresh the sidebar chat list.
		if ($chatId == _chatId && !$temporaryChatEnabled) {
			await refreshChatList(localStorage.token);
		}
	};

	const chatActionHandler = async (_chatId, actionId, modelId, responseMessageId, event = null) => {
		const messages = createMessagesList(history, responseMessageId);

		const res = await chatAction(localStorage.token, actionId, {
			// [Gradient] Actions on legacy messages still dispatch an LLM.
			model: llmSelection([modelId])[0],
			...($activeAssistantId ? { assistant_id: $activeAssistantId } : {}),
			messages: messages.map((m) => ({
				id: m.id,
				role: m.role,
				content: getOutputText(m.output) || m.content,
				info: m.info ? m.info : undefined,
				timestamp: m.timestamp,
				...(m.sources ? { sources: m.sources } : {})
			})),
			...(event ? { event: event } : {}),
			model_item: $models.find((m) => m.id === llmSelection([modelId])[0]), // [Gradient]
			chat_id: _chatId,
			session_id: $socket?.id,
			id: responseMessageId
		}).catch((error) => {
			toast.error(`${error}`);
			messages.at(-1).error = { content: error };
			return null;
		});

		if (res !== null && res.messages) {
			// Update chat history with the new messages
			for (const message of res.messages) {
				history.messages[message.id] = {
					...history.messages[message.id],
					...(history.messages[message.id].content !== message.content
						? { originalContent: history.messages[message.id].content }
						: {}),
					...message
				};
			}
		}

		if ($chatId == _chatId) {
			if (!$config?.features?.enable_v2_threads && !$temporaryChatEnabled) {
				chat = await updateChatById(localStorage.token, _chatId, {
					models: selectedModels,
					messages: messages,
					history: history,
					params: params,
					files: chatFiles
				});

				await refreshChatList(localStorage.token);
			}
		}
	};

	const getChatEventEmitter = async (modelId: string, chatId: string = '') => {
		return setInterval(() => {
			$socket?.emit('usage', {
				action: 'chat',
				model: modelId,
				chat_id: chatId
			});
		}, 1000);
	};

	const createMessagePair = async (userPrompt) => {
		messageInput?.setText('');
		if (selectedModels.length === 0) {
			toast.error($i18n.t('Model not selected'));
		} else {
			const modelId = selectedModels[0];
			const model = $models.filter((m) => m.id === modelId).at(0);

			if (!model) {
				toast.error($i18n.t('Model not found'));
				return;
			}

			const messages = createMessagesList(history, history.currentId);
			const parentMessage = messages.length !== 0 ? messages.at(-1) : null;

			const userMessageId = uuidv4();
			const responseMessageId = uuidv4();

			const userMessage = {
				id: userMessageId,
				parentId: parentMessage ? parentMessage.id : null,
				childrenIds: [responseMessageId],
				role: 'user',
				content: userPrompt ? userPrompt : `[PROMPT] ${userMessageId}`,
				timestamp: Math.floor(Date.now() / 1000)
			};

			const responseMessage = {
				id: responseMessageId,
				parentId: userMessageId,
				childrenIds: [],
				role: 'assistant',
				...($activeAssistantId ? { assistant_id: $activeAssistantId } : {}), // [Gradient]
				content: `[RESPONSE] ${responseMessageId}`,
				done: true,

				model: modelId,
				modelName: model.name ?? model.id,
				modelIdx: 0,
				timestamp: Math.floor(Date.now() / 1000)
			};

			if (parentMessage) {
				parentMessage.childrenIds.push(userMessageId);
				history.messages[parentMessage.id] = parentMessage;
			}
			history.messages[userMessageId] = userMessage;
			history.messages[responseMessageId] = responseMessage;

			history.currentId = responseMessageId;

			await tick();

			if (autoScroll) {
				scrollToBottom();
			}

			if (messages.length === 0) {
				await initChatHandler(history);
			} else {
				await saveChatHandler($chatId, history);
			}
		}
	};

	const addMessages = async ({ modelId, parentId, messages }) => {
		const model = $models.filter((m) => m.id === modelId).at(0);

		let parentMessage = history.messages[parentId];
		let currentParentId = parentMessage ? parentMessage.id : null;
		for (const message of messages) {
			let messageId = uuidv4();

			if (message.role === 'user') {
				const userMessage = {
					id: messageId,
					parentId: currentParentId,
					childrenIds: [],
					timestamp: Math.floor(Date.now() / 1000),
					...message
				};

				if (parentMessage) {
					parentMessage.childrenIds.push(messageId);
					history.messages[parentMessage.id] = parentMessage;
				}

				history.messages[messageId] = userMessage;
				parentMessage = userMessage;
				currentParentId = messageId;
			} else {
				const responseMessage = {
					id: messageId,
					parentId: currentParentId,
					childrenIds: [],
					done: true,
					model: model.id,
					modelName: model.name ?? model.id,
					modelIdx: 0,
					timestamp: Math.floor(Date.now() / 1000),
					...message
				};

				if (parentMessage) {
					parentMessage.childrenIds.push(messageId);
					history.messages[parentMessage.id] = parentMessage;
				}

				history.messages[messageId] = responseMessage;
				parentMessage = responseMessage;
				currentParentId = messageId;
			}
		}

		history.currentId = currentParentId;
		await tick();

		if (autoScroll) {
			scrollToBottom();
		}

		if (messages.length === 0) {
			await initChatHandler(history);
		} else {
			await saveChatHandler($chatId, history);
		}
	};

	const responseCompletionEventHandler = (data, message) => {
		message.output = applyResponseStreamEvent(message.output ?? [], data);
		followStreamingResponse(message.id);

		if (data?.type === 'response.output_text.delta') {
			const value = data.delta ?? '';
			if (!(message.content == '' && value == '\n')) {
				message.content += value;

				if (navigator.vibrate && ($settings?.hapticFeedback ?? false)) {
					navigator.vibrate(5);
				}
				dispatchCallOverlayAudio(message);
			}
		} else if (data?.type === 'response.completed' || data?.type?.endsWith('.done')) {
			message.content = getOutputText(message.output) || message.content;
		}

		history.messages[message.id] = message;
		history = history;
	};

	const chatCompletionEventHandler = async (data, message, conversationId: string) => {
		followStreamingResponse(message.id);
		const { id, done, choices, content, output, sources, selected_model_id, error, usage } = data;
		// [Gradient] The model soev-api reports as having answered (a fallback), kept with the message meta.
		const answeredModel = data.answered_model;
		if ($config?.features?.enable_v2_threads) updateThreadReasoning(message, data);

		// Store raw OR-aligned output items from backend
		if (output) {
			message.output = output;
			message.content = getOutputText(output);
			dispatchCallOverlayAudio(message);
		}

		if (error) {
			await handleOpenAIError(error, message);
		}

		if (sources && !message?.sources) {
			message.sources = sources;
		}

		if (choices && !output) {
			if (choices[0]?.message?.content) {
				// Non-stream response
				message.content += choices[0]?.message?.content;
				dispatchCallOverlayAudio(message);
			} else {
				// Stream response
				let value = choices[0]?.delta?.content ?? '';
				if (message.content == '' && value == '\n') {
					// Ignore a bare leading newline so an empty response stays empty
				} else {
					message.content += value;

					if (navigator.vibrate && ($settings?.hapticFeedback ?? false)) {
						navigator.vibrate(5);
					}
					dispatchCallOverlayAudio(message);
				}
			}
		}

		if (content && !output) {
			// REALTIME_CHAT_SAVE is disabled
			message.content = content;

			if (navigator.vibrate && ($settings?.hapticFeedback ?? false)) {
				navigator.vibrate(5);
			}
			dispatchCallOverlayAudio(message);
		}

		if (selected_model_id) {
			message.selectedModelId = selected_model_id;
			message.arena = true;
		}

		if (usage) {
			message.usage = usage;
		}

		if (answeredModel) {
			message.meta = { ...(message.meta ?? {}), answered_model: answeredModel };
		}

		history.messages[message.id] = message;
		history = history;

		if (done) {
			message.done = true;
			if (
				$config?.features?.enable_v2_threads &&
				$chatId === conversationId &&
				!$temporaryChatEnabled &&
				!message.error
			) {
				updateLastReadAt(conversationId);
			}
			const visibleContent =
				getOutputText(message?.output) || removeAllDetails(message?.content ?? '');

			if ($settings.responseAutoCopy) {
				copyToClipboard(visibleContent);
			}

			if ($settings.responseAutoPlayback && !$showCallOverlay) {
				await tick();
				document.getElementById(`speak-button-${message.id}`)?.click();
			}

			// Emit chat event for TTS (only when call overlay is active)
			dispatchCallOverlayAudio(message, true);
			eventTarget.dispatchEvent(
				new CustomEvent('chat:finish', {
					detail: {
						id: message.id,
						content: visibleContent
					}
				})
			);

			history.messages[message.id] = message;

			// [Gradient] The chat task outlives the answer while it runs post-turn work (follow-ups, title, tags,
			// memory); that work must not hold the stop button, so the answer's own done releases it.
			if (turnAnswered(history)) {
				taskIds = null;
			}

			await tick();
			scheduleResponseScrollToBottom();

			// Fire-and-forget: run chatCompletedHandler for background work
			// (outlet filters, chat save, title gen, follow-ups, tags)
			// without blocking the user from sending new messages.
			chatCompletedHandler(
				conversationId,
				message.model,
				message.id,
				createMessagesList(history, message.id)
			);

			// Process next queued request if any
			await processNextInQueue(conversationId);
		}

		await tick();

		scheduleResponseScrollToBottom();
	};

	//////////////////////////
	// Chat functions
	//////////////////////////

	const handleManualCompact = async () => {
		if (!contextCompactionEnabled) {
			toast.message($i18n.t('Context compaction is disabled'));
			return;
		}

		if (!$chatId || !history?.currentId) {
			toast.message($i18n.t('No chat to compact'));
			return;
		}

		const currentMessage = history.messages?.[history.currentId];
		if (
			generating ||
			taskIds?.length ||
			(currentMessage?.role === 'assistant' && !currentMessage.done)
		) {
			toast.warning($i18n.t('Wait for the current response to finish before compacting.'));
			return;
		}

		const model = atSelectedModel?.id ?? selectedModels.find((modelId) => modelId);
		const toastId = toast.loading($i18n.t('Compacting context...'));

		try {
			const result = await compactChatById(localStorage.token, $chatId, model);
			serverContextUsage = result?.context_usage ?? serverContextUsage;

			if (result?.compacted) {
				toast.success($i18n.t('Context compacted'), { id: toastId });
			} else {
				const skippedReason =
					result?.reason === 'too_short'
						? $i18n.t('Chat is too short to compact')
						: result?.reason === 'empty'
							? $i18n.t('No chat to compact')
							: result?.reason === 'disabled'
								? $i18n.t('Context compaction is disabled')
								: $i18n.t('Nothing to compact');
				toast.message(skippedReason, { id: toastId });
			}

			await loadChat();
		} catch (error) {
			const message = error?.detail ?? error?.message ?? $i18n.t('Context compaction failed');
			toast.error(message, { id: toastId });
		} finally {
			messageInput?.focus({ preventScroll: true });
		}
	};

	const handleStatusCommand = () => {
		messageInput?.showStatus();
		messageInput?.focus({ preventScroll: true });
	};

	// [Gradient] Commands share the initial-default boundary with mentions and drops.
	const handleAssistantCommand = (query = '') => {
		const defaultId = selectAssistant(
			query,
			!history?.currentId && Object.keys(history?.messages ?? {}).length === 0,
			$i18n,
			urlChoosesLLM($page.url.searchParams, $rawModels)
		);
		if (defaultId) selectedModels = [defaultId];
		messageInput?.setText('');
		prompt = '';
		messageInput?.focus({ preventScroll: true });
	};

	const handleForkChat = async (messageId: string | null = null) => {
		if (!$chatId || !history?.currentId) {
			toast.message($i18n.t('No chat to fork'));
			return;
		}
		if (!($user?.permissions?.chat?.import ?? true)) {
			toast.error($i18n.t('Access prohibited'));
			return;
		}

		const currentMessage = history.messages?.[history.currentId];
		if (
			generating ||
			taskIds?.length ||
			(currentMessage?.role === 'assistant' && !currentMessage.done)
		) {
			toast.warning($i18n.t('Wait for the current response to finish before forking.'));
			return;
		}

		const toastId = toast.loading($i18n.t('Forking chat...'));

		try {
			let target: string | number | null = messageId ?? history.currentId;
			if ($config?.features?.enable_v2_threads) {
				target = history.messages[target!]?.position;
				if (typeof target !== 'number') {
					const page: ProjectionPage = await getChatById(localStorage.token, $chatId);
					target = Math.max(0, ...page.messages.filter((m) => m.finished).map((m) => m.position));
				}
			}
			const result = await forkChatById(
				localStorage.token,
				$config?.features?.enable_v2_threads ? (threadPage?.thread_id ?? $chatId) : $chatId,
				target
			);

			if (result?.id) {
				if (!embedded) {
					if ($config?.features?.enable_v2_threads && result.id === $chatId) await loadChat();
					else await goto(`/c/${result.id}`);
					await refreshChatList(localStorage.token, { refreshPinned: true });
				}
				toast.success($i18n.t('Chat forked'), { id: toastId });
			} else {
				toast.error($i18n.t('Failed to fork chat'), { id: toastId });
			}
		} catch (error) {
			toast.error(`${error}`, { id: toastId });
		} finally {
			messageInput?.focus({ preventScroll: true });
		}
	};

	const clearCommandInput = () => {
		messageInput?.setText('');
		prompt = '';
	};

	// NOTE (Gradient): upstream v0.9.5 split this entry point into a small
	// `submitPrompt(inputContent, inputFiles)` that just stages a user message,
	// plus a `submitHandler(...)` for the validation/preflight body. Our fork's
	// call sites still invoke `submitPrompt(userPrompt, { _raw })` end-to-end,
	// so this single function continues to own both responsibilities. Adopting
	// the split is a follow-up that touches every call site.
	//
	// Phase 1 left this comment in but new upstream call sites in the merge
	// reference `submitHandler` by name (9 of them across this file). Aliasing
	// keeps both names live without rewriting every call site.
	// [Gradient] `inputFiles` are the files of a message released from the queue. Such a message is sent
	// with its own files and leaves the composer's draft (text and files) alone.
	const submitPrompt = async (userPrompt, inputFiles: ChatAttachment[] | null = null) => {
		const queued = Array.isArray(inputFiles);
		const turnFiles: ChatAttachment[] = queued ? inputFiles : files;
		const clearComposer = () => {
			if (queued) return;
			messageInput?.setText('');
			prompt = '';
			files = [];
		};
		if ($config?.features?.enable_v2_threads) selectedModels = selectedModels.slice(0, 1);
		const _selectedModels = selectedModels.map((modelId) =>
			$models.map((m) => m.id).includes(modelId) ? modelId : ''
		);

		if (!equal(selectedModels, _selectedModels)) {
			selectedModels = _selectedModels;
		}

		if (String(userPrompt).trim() === '/compact') {
			clearCommandInput();
			await handleManualCompact();
			return;
		}
		if (String(userPrompt).trim() === '/status') {
			clearCommandInput();
			handleStatusCommand();
			return;
		}
		if (String(userPrompt).trim() === '/fork') {
			clearCommandInput();
			await handleForkChat();
			return;
		}
		// [Gradient] /assistant replaces the fork-only /model command.
		const assistantCommandMatch = String(userPrompt)
			.trim()
			.match(/^\/assistant(?:\s+([\s\S]+))?$/);
		if (assistantCommandMatch) {
			handleAssistantCommand(assistantCommandMatch[1]?.trim() ?? '');
			return;
		}

		if (pendingOAuthTools.length > 0) {
			toast.warning($i18n.t('Please connect all required integrations before sending a message'));
			return;
		}
		// [Claude] GRA-892: while the agent's question waits, only its answer is accepted (decision 68).
		if (waitingQuestion(history)) {
			toast.warning($i18n.t('Answer the question above first: allow the action or not.'));
			return;
		}
		if (userPrompt === '' && turnFiles.length === 0) {
			toast.error($i18n.t('Please enter a prompt'));
			return;
		}
		if (selectedModels.includes('')) {
			toast.error($i18n.t('Model not selected'));
			return;
		}
		const form = getChatVariablesForm(selectedModelIds, chatVariables, $models);
		if (form.conflicts.length > 0) {
			showChatVariablesModal = true;
			toast.error($i18n.t('Chat Variables have conflicting model definitions'));
			return;
		}
		if (form.missing || form.empty) {
			showChatVariablesModal = true;
			return;
		}

		if (
			($config?.file?.max_count ?? null) !== null &&
			turnFiles.length + chatFiles.length > $config?.file?.max_count
		) {
			toast.error(
				$i18n.t(`You can only chat with a maximum of {{maxCount}} file(s) at a time.`, {
					maxCount: $config?.file?.max_count
				})
			);
			return;
		}

		if (
			$config?.features?.enable_web_search_confirmation &&
			webSearchActive &&
			!webSearchConfirmed
		) {
			pendingWebSearchPrompt = userPrompt ?? '';
			openWebSearchConfirm();
			return;
		}

		if (
			($chatRequestQueues[$chatId] ?? []).some((m) => isAwaitingUpload(m.files)) ||
			isAwaitingUpload(turnFiles)
		) {
			chatRequestQueues.update((q) => ({
				...q,
				[$chatId]: [...(q[$chatId] ?? []), { id: uuidv4(), prompt: userPrompt, files: turnFiles }]
			}));
			clearComposer();
			return;
		}

		// Check if the assistant is still generating the main response
		// (don't block on background tasks like title gen, follow-ups, tags)
		const lastMessage = history.currentId ? history.messages[history.currentId] : null;
		const isGenerating = lastMessage && lastMessage.role === 'assistant' && !lastMessage.done;

		if (isGenerating) {
			if ($settings?.enableMessageQueue ?? true) {
				// Enqueue the request
				const _files = structuredClone(turnFiles);
				chatRequestQueues.update((q) => ({
					...q,
					[$chatId]: [...(q[$chatId] ?? []), { id: uuidv4(), prompt: userPrompt, files: _files }]
				}));
				clearComposer();
				return;
			} else {
				// Interrupt: stop current generation and proceed
				await interruptResponse();
			}
		}

		if (history?.currentId) {
			const currentMessage = history.messages[history.currentId];

			if (currentMessage.error && !currentMessage.content) {
				// Error in response
				toast.error($i18n.t(`Oops! There was an error in the previous response.`));
				return;
			}
		}

		rememberComposerPreferences(currentComposerPreferences());

		const messages = createMessagesList(history, history.currentId);
		const _files = structuredClone(turnFiles);

		// [Gradient] 'url' — a web page attached for the agent to fetch live
		// (GRA-222). It joins the chat-level attachments for the same reason
		// 'text' does: an attached page stays part of the conversation's
		// context, not just the turn it was attached to.
		chatFiles.push(
			..._files.filter(
				(item) =>
					['doc', 'text', 'url', 'note', 'meeting', 'chat', 'folder', 'collection'].includes(
						item.type
					) ||
					(item.type === 'file' && !(item?.content_type ?? '').startsWith('image/'))
			)
		);
		chatFiles = chatFiles.filter(
			// Remove duplicates
			(item, index, array) =>
				array.findIndex((i) => JSON.stringify(i) === JSON.stringify(item)) === index
		);

		clearComposer();

		// Create user message
		let userMessageId = uuidv4();
		let userMessage = {
			id: userMessageId,
			parentId: messages.length !== 0 ? messages.at(-1).id : null,
			childrenIds: [],
			role: 'user',
			content: userPrompt,
			files: _files.length > 0 ? _files : undefined,
			timestamp: Math.floor(Date.now() / 1000), // Unix epoch
			models: selectedModels
		};

		// Add message to history and Set currentId to messageId
		history.messages[userMessageId] = userMessage;
		history.currentId = userMessageId;

		// Focus after staging, except during voice calls (avoids the mobile keyboard).
		if (!$showCallOverlay) messageInput?.focus({ preventScroll: true });

		// Append messageId to childrenIds of parent message
		if (messages.length !== 0) {
			history.messages[messages.at(-1).id].childrenIds.push(userMessageId);
		}

		saveSessionSelectedModels();

		// [Gradient] Pre-create the chat record before dispatching the first
		// message so the chat row (with its assistant binding) exists before the
		// LLM completion request kicks off. Upstream v0.9.5 moved chat
		// creation to the /chat/completions code path. initChatHandler calls
		// createNewChat and sets $chatId; sendMessage then forwards that
		// chat_id so the backend appends to the existing row instead of
		// creating a duplicate.
		if (!$config?.features?.enable_v2_threads && !$chatId && !embedded) {
			await initChatHandler(history);
		}

		await sendMessage(history, userMessageId, { newChat: true });
	};

	const submitHandler = submitPrompt;

	const sendMessage = async (
		_history,
		parentId: string,
		{
			messages = null,
			modelId = null,
			modelIdx = null,
			regenerationPrompt = null
		}: {
			messages?: any[] | null;
			modelId?: string | null;
			modelIdx?: number | null;
			regenerationPrompt?: string | null;
		} = {}
	) => {
		if (autoScroll) {
			scrollToBottom();
		}

		let _chatId = JSON.parse(JSON.stringify($chatId));
		_history = structuredClone(_history);

		const responseMessageIds: Record<PropertyKey, string> = {};
		// If modelId is provided, use it, else use selected model
		let selectedModelIds = modelId
			? [modelId]
			: atSelectedModel !== undefined
				? [atSelectedModel.id]
				: selectedModels;
		// [Gradient] Legacy regeneration and compare must obey split request dispatch.
		selectedModelIds = llmSelection(selectedModelIds);
		if ($config?.features?.enable_v2_threads) selectedModelIds = selectedModelIds.slice(0, 1);
		if (!modelId && history.messages[parentId]) {
			history.messages[parentId].models = [...selectedModelIds];
		}

		// Create response messages for each selected model
		// Build message_ids list: [{model_id, message_id, modelIdx}, ...]
		// Uses an array instead of a dict to support duplicate model IDs in side-by-side chat.
		// modelIdx identifies each side-by-side column so the backend can persist it; without
		// it, duplicate models collapse into one another when the chat is reloaded.
		const messageIdsList: Array<{ model_id: string; message_id: string; modelIdx: number }> = [];
		for (const [_modelIdx, modelId] of selectedModelIds.entries()) {
			const model = $models.filter((m) => m.id === modelId).at(0);

			if (model) {
				let responseMessageId = uuidv4();
				let responseMessage = {
					parentId: parentId,
					id: responseMessageId,
					childrenIds: [],
					role: 'assistant',
					...($activeAssistantId ? { assistant_id: $activeAssistantId } : {}), // [Gradient]
					content: '',
					done: false,
					model: model.id,
					modelName: model.name ?? model.id,
					modelIdx: modelIdx ? modelIdx : _modelIdx,
					timestamp: Math.floor(Date.now() / 1000) // Unix epoch
				};

				// Add message to history and Set currentId to messageId
				history.messages[responseMessageId] = responseMessage;
				history.currentId = responseMessageId;

				// Append messageId to childrenIds of parent message
				if (parentId !== null && history.messages[parentId]) {
					history.messages[parentId].childrenIds = [
						...history.messages[parentId].childrenIds,
						responseMessageId
					];
				}

				responseMessageIds[`${modelId}-${modelIdx ? modelIdx : _modelIdx}`] = responseMessageId;
				messageIdsList.push({
					model_id: modelId,
					message_id: responseMessageId,
					modelIdx: modelIdx ? modelIdx : _modelIdx
				});
			}
		}
		history = history;

		// Empty embedded drafts create their backing chat only when the first message is sent.
		if (!_chatId && !$config?.features?.enable_v2_threads) {
			if (embedded && onCreateEmbeddedChat) {
				const createdChat = await onCreateEmbeddedChat();
				if (!createdChat?.id) {
					toast.error($i18n.t('Failed to create chat'));
					return;
				}

				chat = createdChat;
				_chatId = createdChat.id;
				loadedChatIdProp = _chatId;
				await chatId.set(_chatId);
				await chatTitle.set(createdChat?.chat?.title ?? createdChat?.title ?? $i18n.t('Chat'));

				params = structuredClone(createdChat?.chat?.params ?? {});
				delete params.note_id;
				chatFiles = mergeFiles(chatFiles, createdChat?.chat?.files ?? []);
				await onSelectEmbeddedChat?.(_chatId);
			} else if ($temporaryChatEnabled) {
				_chatId = temporaryChatId($socket?.id);
				await chatId.set(_chatId);
			}
			await tick();
		}

		await tick();

		// Re-clone history so sendMessageSocket gets the response messages we just added
		_history = structuredClone(history);

		// Vision capability check
		for (const mid of selectedModelIds) {
			const model = $models.filter((m) => m.id === mid).at(0);
			if (model) {
				const hasImages = createMessagesList(_history, parentId).some((message) =>
					message.files?.some(
						(file) => file.type === 'image' || (file?.content_type ?? '').startsWith('image/')
					)
				);

				if (
					hasImages &&
					!(model.info?.meta?.capabilities?.vision ?? true) &&
					!imageGenerationEnabled
				) {
					toast.error(
						$i18n.t('Model {{modelName}} is not vision capable', {
							modelName: model.name ?? model.id
						})
					);
				}
			}
		}

		// Single request — backend fans out to all models
		const primaryModelId = selectedModelIds[0];
		const primaryModel = $models.filter((m) => m.id === primaryModelId).at(0);
		const primaryResponseMessageId = messageIdsList[0]?.message_id;

		if (primaryModel && primaryResponseMessageId) {
			const chatEventEmitter = await getChatEventEmitter(primaryModel.id, _chatId);

			try {
				scrollToBottom();
				await sendMessageSocket(
					primaryModel,
					messages && messages.length > 0
						? messages
						: createMessagesList(_history, primaryResponseMessageId),
					_history,
					primaryResponseMessageId,
					_chatId,
					{
						// Always forward the message_ids list (not just for multi-model sends) so the
						// backend persists each response's modelIdx — including single-column
						// regenerations in a duplicate-model chat, which would otherwise lose their
						// column identity and collapse on reload.
						messageIdsList: messageIdsList.length > 0 ? messageIdsList : undefined,
						regenerationPrompt
					}
				);
			} finally {
				if (chatEventEmitter) clearInterval(chatEventEmitter);
			}
		}
	};

	const supportsComposerFeature = (feature: string) =>
		(atSelectedModel?.id ? [atSelectedModel.id] : selectedModels).every(
			(id) =>
				(
					($models.find((model) => model.id === id)?.info?.meta?.capabilities ?? {}) as Record<
						string,
						boolean
					>
				)[feature] ?? true
		);

	const getFeatures = () => {
		// [Gradient] This chat's external connection selection accompanies each fresh input.
		let features: Record<string, unknown> = { tool_source_ids: selectedToolSourceIds };

		if ($config?.features)
			features = {
				...features,
				voice: $showCallOverlay,
				image_generation:
					supportsComposerFeature('image_generation') &&
					$config?.features?.enable_image_generation &&
					$user?.permissions?.features?.image_generation
						? imageGenerationEnabled
						: false,
				code_interpreter:
					supportsComposerFeature('code_interpreter') &&
					!$selectedTerminalId &&
					$config?.features?.enable_code_interpreter &&
					$user?.permissions?.features?.code_interpreter
						? codeInterpreterEnabled
						: false,
				document_writer:
					supportsComposerFeature('document_writer') &&
					$config?.features?.enable_document_writer &&
					$user?.permissions?.features?.document_writer
						? documentWriterEnabled
						: false,
				workspace: sandboxAvailable() ? workspaceEnabled : false,
				// [Gradient] A family known to have no grant is never sent on.
				live_documents: $config?.features?.enable_live_documents
					? grantedLiveState(liveDocumentsState, liveGranted($liveGrants, 'live_documents'))
					: 'off',
				live_mail: $config?.features?.enable_live_mail
					? grantedLiveState(liveMailState, liveGranted($liveGrants, 'mail'))
					: 'off',
				web_search: webSearchActive
			};

		if ($settings?.memory ?? $config?.features?.enable_memories ?? false) {
			features = { ...features, memory: true };
		}

		return features;
	};

	const getStopTokens = () => {
		const stop = params?.stop ?? $settings?.params?.stop;
		if (!stop) return undefined;

		const tokens = Array.isArray(stop) ? stop : stop.split(',').map((s) => s.trim());

		return tokens
			.filter(Boolean)
			.map((token) => decodeURIComponent(JSON.parse(`"${token.replace(/"/g, '\\"')}"`)));
	};

	const sendMessageSocket = async (
		model,
		_messages,
		_history,
		responseMessageId,
		_chatId,
		{
			messageIdsList,
			regenerationPrompt,
			continueResponse = false
		}: {
			messageIdsList?: Array<{ model_id: string; message_id: string }>;
			regenerationPrompt?: string | null;
			continueResponse?: boolean;
		} = {}
	) => {
		// [Gradient] Continue on a legacy response also dispatches the independently selected LLM.
		if (!isLLM(model)) model = $models.find((m) => m.id === llmSelection(selectedModels)[0]);
		if (!model) {
			toast.error($i18n.t('Model not found'));
			return;
		}
		const responseMessage = _history.messages[responseMessageId];
		const userMessage = _history.messages[responseMessage.parentId];

		const chatMessageFiles = _messages
			.filter((message) => message.files)
			.flatMap((message) => message.files);

		// Filter chatFiles to only include files that are in the chatMessageFiles
		chatFiles = chatFiles.filter((item) => {
			const fileExists = chatMessageFiles.some((messageFile) => messageFile.id === item.id);
			return fileExists;
		});

		let files = structuredClone(chatFiles);
		// [Gradient] 'url' must be in this list or the attachment never reaches
		// the request payload, and the agent is told nothing was attached — the
		// exact shape of the GRA-222 bug this fixes.
		files.push(
			...(userMessage?.files ?? []).filter(
				(item) =>
					['doc', 'text', 'url', 'note', 'meeting', 'chat', 'collection', 'folder'].includes(
						item.type
					) ||
					(item.type === 'file' && !(item?.content_type ?? '').startsWith('image/'))
			)
		);
		// Remove duplicates
		files = files.filter((item, index, array) => array.findIndex((i) => equal(i, item)) === index);

		scrollToBottom();
		eventTarget.dispatchEvent(
			new CustomEvent('chat:start', {
				detail: {
					id: responseMessageId
				}
			})
		);
		await tick();

		let userLocation;
		if ($settings?.userLocation) {
			userLocation = await getAndUpdateUserLocation(localStorage.token).catch((err) => {
				console.error(err);
				return undefined;
			});
		}

		const stream =
			model?.info?.params?.stream_response ??
			$settings?.params?.stream_response ??
			params?.stream_response ??
			true;
		// Always include system prompt — backend extracts it and prepends to DB messages.
		// Only temp chats need conversation messages (persisted chats load from DB).
		let messages: any[] = [
			params?.system || $settings.system
				? { role: 'system', content: `${params?.system ?? $settings?.system ?? ''}` }
				: undefined
		].filter(Boolean);

		if ($temporaryChatEnabled) {
			messages = [
				...messages,
				..._messages.map((message) => ({
					...message,
					...(message.output && message.role === 'assistant'
						? { output: message.output }
						: { content: processDetails(message.content) })
				}))
			].filter((message) => message);

			messages = messages
				.map((message) => {
					const imageFiles = (message?.files ?? []).filter(
						(file) => file.type === 'image' || (file?.content_type ?? '').startsWith('image/')
					);

					if (message.output && message.role === 'assistant') {
						return { role: message.role, model: message.model, output: message.output };
					}

					if (message.role === 'user' && imageFiles.length > 0) {
						return {
							role: message.role,
							content: [
								{
									type: 'text',
									text: message?.merged?.content ?? message.content
								},
								...imageFiles.map((file) => ({
									type: 'image_url',
									image_url: {
										url: file.url
									}
								}))
							]
						};
					}

					return {
						role: message.role,
						content: message?.merged?.content ?? message.content
					};
				})
				.filter(
					(message) =>
						message?.role === 'user' || message?.content?.trim() || message?.output?.length
				);
		}

		const toolIds = [];
		const toolServerIds = [];

		for (const toolId of selectedToolIds) {
			if (toolId.startsWith('direct_server:')) {
				let serverId = toolId.replace('direct_server:', '');
				// Check if serverId is a number
				if (!isNaN(parseInt(serverId))) {
					toolServerIds.push(parseInt(serverId));
				} else {
					toolServerIds.push(serverId);
				}
			} else {
				toolIds.push(toolId);
			}
		}

		// Only send terminal_id if the model has terminal capability enabled
		const terminalEnabled = model.info?.meta?.capabilities?.terminal ?? true;
		const useChatVariablesFallback =
			$config?.features?.enable_v2_threads ||
			!_chatId ||
			$temporaryChatEnabled ||
			isTemporaryChatId(_chatId);

		const v2 = $config?.features?.enable_v2_threads;
		const controller = v2 ? new AbortController() : null;
		if (controller) {
			generationController = controller;
			generating = true;
			followStreamingResponse(responseMessageId);
		}
		const complete = v2
			? (token: string, body: Record<string, unknown>, url?: string) =>
					generateThreadCompletion(
						token,
						body,
						{
							signal: controller!.signal,
							created: async (id) => {
								if ($chatId !== _chatId || !history.messages[responseMessageId]) {
									controller!.abort();
									return;
								}
								chatRequestQueues.update((q) => {
									if (!q[_chatId]?.length) return q;
									const { [_chatId]: pending, ...rest } = q;
									return { ...rest, [id]: [...pending, ...(rest[id] ?? [])] };
								});
								_chatId = id;
								chatId.set(id);
								if (!embedded) {
									window.history.replaceState(window.history.state, '', `/c/${id}`);
									void refreshChatList(localStorage.token).catch(console.error);
								}
								const folderId = ($selectedFolder as { id: string } | null)?.id;
								if (folderId) {
									void refreshFolderChatLists(folderId).catch(console.error);
								}
								selectedFolder.set(null);
								await saveChatHandler(id, history);
							},
							chunk: async (data) => {
								if ($chatId === _chatId && history.messages[responseMessageId])
									await chatCompletionEventHandler(
										data,
										history.messages[responseMessageId],
										_chatId
									);
							}
						},
						url
					)
			: generateOpenAIChatCompletion;
		const res = await complete(
			localStorage.token,
			{
				stream: stream,
				model: model.id,
				...(messages.length > 0 ? { messages } : {}),
				params: {
					...$settings?.params,
					...params,
					stop: getStopTokens()
				},

				files: (files?.length ?? 0) > 0 ? files : undefined,

				filter_ids: selectedFilterIds.length > 0 ? selectedFilterIds : undefined,
				tool_ids: toolIds.length > 0 ? toolIds : undefined,
				terminal_id:
					terminalEnabled &&
					supportsComposerFeature('terminal') &&
					($terminalServers ?? []).some((t) => t.id && t.id === $selectedTerminalId)
						? $selectedTerminalId
						: undefined,
				tool_servers: [
					...($toolServers ?? []).filter(
						(server, idx) => toolServerIds.includes(idx) || toolServerIds.includes(server?.id)
					),
					// Direct terminal servers — always included when enabled (not routed through selectedToolIds)
					...($terminalServers ?? []).filter((t) => !t.id)
				],
				features: getFeatures(),
				metadata: {
					user_language: $i18n.language
				},
				variables: {
					...getPromptVariables(
						$user?.name,
						$settings?.userLocation ? userLocation : undefined,
						$user?.email
					)
				},
				...(useChatVariablesFallback ? { chat_variables: chatVariables } : {}),
				model_item: $models.find((m) => m.id === model.id),
				...($activeAssistantId ? { assistant_id: $activeAssistantId } : {}), // [Gradient]

				session_id: $socket?.id,
				chat_id: (v2 ? threadPage?.thread_id : null) || _chatId || undefined,
				folder_id: $selectedFolder?.id ?? undefined,

				id: responseMessageId,
				...(messageIdsList ? { message_ids: messageIdsList } : {}),
				parent_id: userMessage?.parentId ?? null,
				user_message: userMessage,
				...(regenerationPrompt ? { regeneration_prompt: regenerationPrompt } : {}),
				...(continueResponse ? { assistant_message_id: responseMessageId } : {}),

				background_tasks: {
					// [Gradient] Chats are pre-created for agent binding; parentId identifies the first turn.
					...(!$temporaryChatEnabled &&
					((userMessage?.parentId ?? null) === null ||
						(embedded &&
							(userMessage?.parentId ?? null) === null &&
							createMessagesList(_history, responseMessageId).length === 2))
						? {
								title_generation: $settings?.title?.auto ?? true,
								tags_generation: $settings?.autoTags ?? true
							}
						: {}),
					follow_up_generation: $settings?.autoFollowUps ?? true
				}
			},
			`${WEBUI_BASE_URL}/api`
		).catch(async (error) => {
			if (error?.name === 'AbortError') {
				responseMessage.done = true;
				return null;
			}
			console.error(error);

			let errorMessage = error;
			if (error?.error?.message) {
				errorMessage = error.error.message;
			} else if (error?.message) {
				errorMessage = error.message;
			}

			if (typeof errorMessage === 'object') {
				errorMessage = $i18n.t(`There was a problem generating a response.`);
			}

			toast.error(`${errorMessage}`);
			responseMessage.error = {
				content: error
			};

			responseMessage.done = true;

			history.messages[responseMessageId] = responseMessage;
			history.currentId = responseMessageId;

			return null;
		});

		if (v2) updateThreadReasoning(responseMessage, { done: true });
		if (generationController === controller) {
			generationController = null;
			generating = false;
		}

		if (res) {
			if (v2 && $chatId === _chatId) refreshThreadProjection(_chatId);
			if (res.error) {
				await handleOpenAIError(res.error, responseMessage);
			} else {
				// Backend returns task_ids (multi-model) or task_id (single model)
				// [Gradient] Unless the answer's done already arrived: the task then only runs post-turn work.
				if (!turnAnswered(history)) {
					onToolCallResolved(res);
				}

				// Backend returns chat_id for new chats — set store + URL.
				// Only update if the user hasn't navigated to a different chat
				// while the request was in flight (prevents overwriting $chatId
				// and causing spurious toast notifications / state duplication).
				if (!v2 && res.chat_id && $chatId !== res.chat_id && $chatId === _chatId) {
					chatRequestQueues.update((q) => {
						if (!q[_chatId]?.length) return q;

						const { [_chatId]: pendingQueue, ...rest } = q;
						return {
							...rest,
							[res.chat_id]: [...pendingQueue, ...(rest[res.chat_id] ?? [])]
						};
					});
					await chatId.set(res.chat_id);
					if (!$temporaryChatEnabled && !embedded) {
						window.history.replaceState(window.history.state, '', `/c/${res.chat_id}`);
						await refreshChatList(localStorage.token);

						// Persist chat-level params (system prompt, advanced
						// params) that the backend doesn't receive in the
						// chat completion request.  Files are now persisted
						// by the backend at chat creation time.
						if (!$config?.features?.enable_v2_threads && Object.keys(params).length > 0) {
							await updateChatById(localStorage.token, res.chat_id, {
								params: params
							});
						}
					}
				}
			}
		}

		await tick();
		if (shouldAutoScrollResponse()) {
			scrollToBottom();
		}
	};

	const handleOpenAIError = async (error, responseMessage) => {
		let errorMessage = '';
		let innerError;

		if (error) {
			innerError = error;
		}

		if ('detail' in innerError) {
			// FastAPI error
			toast.error(innerError.detail);
			errorMessage = innerError.detail;
		} else if ('error' in innerError) {
			// OpenAI error
			if ('message' in innerError.error) {
				toast.error(innerError.error.message);
				errorMessage = innerError.error.message;
			} else {
				toast.error(innerError.error);
				errorMessage = innerError.error;
			}
		} else if ('message' in innerError) {
			// OpenAI error
			toast.error(innerError.message);
			errorMessage = innerError.message;
		}

		responseMessage.error = {
			content: errorMessage,
			...turnErrorDetails(innerError?.error ?? innerError)
		};
		responseMessage.done = true;

		if (responseMessage.statusHistory) {
			responseMessage.statusHistory = responseMessage.statusHistory.filter(
				(status) => status.action !== 'knowledge_search'
			);
		}

		history.messages[responseMessage.id] = responseMessage;
	};

	const stopResponse = async (processQueue = true) => {
		const responseMessage = history.currentId ? history.messages[history.currentId] : null;
		const hasTaskIds = (taskIds?.length ?? 0) > 0;
		const hasPendingAssistantResponse =
			!!$chatId &&
			(hasTaskIds || (responseMessage?.role === 'assistant' && responseMessage?.done !== true));

		if (hasTaskIds || hasPendingAssistantResponse) {
			if ($chatId) {
				await stopTasksByChatId(
					localStorage.token,
					$config?.features?.enable_v2_threads ? (threadPage?.thread_id ?? $chatId) : $chatId
				).catch((error) => {
					toast.error(`${error}`);
					return null;
				});
			}

			taskIds = null;

			// Set all response messages to done
			if (responseMessage?.parentId && history.messages[responseMessage.parentId]) {
				for (const messageId of history.messages[responseMessage.parentId].childrenIds) {
					history.messages[messageId].done = true;
				}
			}

			if (responseMessage) {
				history.messages[history.currentId] = responseMessage;
			}

			if (shouldAutoScrollResponse()) {
				scrollToBottom();
			}
		}

		if (generating) {
			generating = false;
			generationController?.abort();
			generationController = null;
		}

		if (processQueue) {
			await processNextInQueue($chatId);
		}
	};

	const submitMessage = async (parentId, prompt) => {
		let userPrompt = prompt;
		let userMessageId = uuidv4();

		let userMessage = {
			id: userMessageId,
			parentId: parentId,
			childrenIds: [],
			role: 'user',
			content: userPrompt,
			models: selectedModels,
			timestamp: Math.floor(Date.now() / 1000) // Unix epoch
		};

		if (parentId !== null) {
			history.messages[parentId].childrenIds = [
				...history.messages[parentId].childrenIds,
				userMessageId
			];
		}

		history.messages[userMessageId] = userMessage;
		history.currentId = userMessageId;

		await tick();

		if (autoScroll) {
			scrollToBottom();
		}

		await sendMessage(history, userMessageId);
	};

	const replayThreadInput = async (
		input: import('$lib/utils/threadRegeneration').ThreadRegeneration
	) => {
		restoreComposerPreferences(composerFromFeatures(input.features));
		selectedModels = [input.model];
		const id = uuidv4();
		const parentId = history.currentId;
		history.messages[id] = {
			id,
			parentId,
			childrenIds: [],
			role: 'user',
			content: input.content,
			files: input.files,
			models: [input.model],
			regenerate_from: input.regenerate_from,
			edit_from: input.edit_from,
			timestamp: Math.floor(Date.now() / 1000)
		};
		if (parentId) history.messages[parentId].childrenIds.push(id);
		history.currentId = id;
		await sendMessage(history, id, { modelId: input.model });
	};

	const switchThreadVersion = async (id: string) => {
		if (
			readOnly ||
			generating ||
			generationController ||
			regeneratingThread ||
			switchingThread ||
			taskIds?.length
		)
			return;
		if (!threadVersions.some((version) => version.thread_id === id) || threadPage?.thread_id === id)
			return;
		const conversation = $chatId;
		switchingThread = true;
		clearTimeout(threadRefreshTimer);
		try {
			const page = await loadThreadProjection(conversation, '', id);
			if ($chatId !== conversation) return;
			threadPage = page;
			history = buildThreadHistory(page, threadVersions);
		} catch (error) {
			toast.error(`${error}`);
		} finally {
			switchingThread = false;
		}
	};

	const createThreadVersion = async (
		page: ProjectionPage,
		at: number,
		input: import('$lib/utils/threadRegeneration').ThreadRegeneration,
		kind: VersionKind
	) => {
		const conversation = $chatId;
		const api = threadAPI(localStorage.token);
		const fork = await api.fork(page.thread_id, at, true, kind);
		if ($chatId !== conversation) return;
		// The fork copied this prefix verbatim; no projection read is needed before sending.
		threadVersions = (await api.versions(fork.thread_id)).items;
		if ($chatId !== conversation) return;
		threadPage = {
			...page,
			thread_id: fork.thread_id,
			next_cursor: null,
			messages: page.messages.filter((view) => view.position <= at)
		};
		history = buildThreadHistory(threadPage, threadVersions);
		await replayThreadInput(input);
		void refreshChatList(localStorage.token).catch(console.error);
	};

	const editThreadMessage = async (messageId: string, content: string) => {
		if (
			readOnly ||
			generating ||
			generationController ||
			regeneratingThread ||
			switchingThread ||
			taskIds?.length
		)
			return;
		const message = history.messages[messageId];
		if (!threadPage || message?.role !== 'user' || !message.position) return;
		regeneratingThread = true;
		try {
			const { at, input } = threadEditInput(
				threadPage,
				message.position,
				content,
				selectedModels[0],
				chatFeatures()
			);
			await createThreadVersion(threadPage, at, input, 'edit');
		} catch (error) {
			toast.error(`${error}`);
		} finally {
			regeneratingThread = false;
		}
	};

	const regenerateResponse = async (message, suggestionPrompt = null) => {
		if ($config?.features?.enable_v2_threads) {
			if (
				!canRegenerateResponse(
					$config,
					$user,
					message.id === history.currentId,
					message.done,
					!(readOnly || generating || generationController || regeneratingThread || taskIds?.length)
				)
			)
				return;
			regeneratingThread = true;
			const sourceId = $chatId;
			try {
				const page = await loadThreadProjection(sourceId, '', threadPage?.thread_id);
				if ($chatId !== sourceId) return;
				const last = page.messages.at(-1);
				if (message.position && message.position !== last?.position)
					throw new Error($i18n.t('Reload this chat to continue'));
				const { at, input } = threadRegenerationInput(page, message.model, chatFeatures());
				await createThreadVersion(page, at, input, 'regenerate');
			} catch (error) {
				toast.error(`${error}`);
			} finally {
				regeneratingThread = false;
			}
			return;
		}
		if (history.currentId) {
			let userMessage = history.messages[message.parentId];

			if (!userMessage) {
				toast.error($i18n.t('Parent message not found'));
				return;
			}

			if (autoScroll) {
				scrollToBottom();
			}

			await sendMessage(history, userMessage.id, {
				...(suggestionPrompt
					? {
							messages: createMessagesList(history, message.id),
							regenerationPrompt: suggestionPrompt
						}
					: {}),
				...((userMessage?.models ?? [...selectedModels]).length > 1
					? {
							// If multiple models are selected, use the model from the message
							modelId: message.model,
							modelIdx: message.modelIdx
						}
					: {})
			});
		}
	};

	const continueResponse = async () => {
		const _chatId = JSON.parse(JSON.stringify($chatId));

		if (history.currentId && history.messages[history.currentId].done == true) {
			const responseMessage = history.messages[history.currentId];
			responseMessage.done = false;
			await tick();

			const model = $models
				.filter((m) => m.id === (responseMessage?.selectedModelId ?? responseMessage.model))
				.at(0);

			if (model) {
				await sendMessageSocket(
					model,
					createMessagesList(history, responseMessage.id),
					history,
					responseMessage.id,
					_chatId,
					{ continueResponse: true }
				);
			}
		}
	};

	const mergeResponses = async (messageId, responses, _chatId) => {
		const message = history.messages[messageId];
		const mergedResponse = {
			status: true,
			content: ''
		};
		message.merged = mergedResponse;
		history.messages[messageId] = message;

		try {
			generating = true;
			const [res, controller] = await generateMoACompletion(
				localStorage.token,
				message.model ?? '',
				message.parentId ? history.messages[message.parentId].content : '',
				responses
			);

			if (res && res.ok && res.body && generating) {
				generationController = controller as AbortController;
				const textStream = await createOpenAITextStream(
					res.body,
					Boolean($settings?.splitLargeChunks ?? false)
				);
				for await (const update of textStream) {
					const { value, done, sources, error, usage } = update;
					if (error || done) {
						generating = false;
						generationController = null;
						break;
					}

					if (mergedResponse.content == '' && value == '\n') {
						continue;
					} else {
						mergedResponse.content += value;
						history.messages[messageId] = message;
					}

					scheduleResponseScrollToBottom();
				}

				await saveChatHandler(_chatId, history);
			} else {
				console.error(res);
			}
		} catch (e) {
			console.error(e);
		}
	};

	const initChatHandler = async (history) => {
		let _chatId = $chatId;
		const selectedFolderId = $selectedFolder?.id;

		if (!$temporaryChatEnabled) {
			chat = await createNewChat(
				localStorage.token,
				{
					id: _chatId,
					title: $i18n.t('New Chat'),
					features: chatFeatures(),
					models: selectedModels,
					system: $settings.system ?? undefined,
					params: params,
					history: history,
					messages: createMessagesList(history, history.currentId),
					tags: [],
					timestamp: Date.now()
				},
				$selectedFolder?.id,
				chatVariables ?? null,
				// [Gradient]
				$activeAssistantId ? { assistant_id: $activeAssistantId } : null
			);

			_chatId = chat.id;
			await chatId.set(_chatId);

			if (!embedded) {
				window.history.replaceState(window.history.state, '', `/c/${_chatId}`);
			}

			await tick();

			if (!embedded) {
				await refreshChatList(localStorage.token);
			}

			if (selectedFolderId) {
				await refreshFolderChatLists(selectedFolderId, chat);
			}

			selectedFolder.set(null);
		} else {
			_chatId = temporaryChatId($socket?.id);
			await chatId.set(_chatId);
		}
		await tick();

		return _chatId;
	};

	let chatSaveQueue = Promise.resolve();
	let savedThreadFeatures: { id: string; features: Record<string, unknown> } | null = null;
	const saveChatHandler = (_chatId, history) => {
		if ($chatId !== _chatId || $temporaryChatEnabled) return chatSaveQueue;
		if ($config?.features?.enable_v2_threads) {
			const features = chatFeatures();
			chatSaveQueue = chatSaveQueue
				.then(async () => {
					if (savedThreadFeatures?.id === _chatId && equal(savedThreadFeatures.features, features))
						return;
					await updateChatById(localStorage.token, _chatId, { features });
					savedThreadFeatures = { id: _chatId, features };
				})
				.catch(() => {
					toast.error($i18n.t('Failed to save settings'));
				});
			return chatSaveQueue;
		}
		const payload = {
			models: selectedModels,
			history: structuredClone(history),
			messages: createMessagesList(history, history.currentId),
			params: structuredClone(params),
			files: structuredClone(chatFiles),
			features: chatFeatures()
		};
		chatSaveQueue = chatSaveQueue
			.then(async () => {
				const saved = await updateChatById(localStorage.token, _chatId, payload);
				if ($chatId === _chatId) chat = saved;
			})
			.catch(() => {
				toast.error($i18n.t('Failed to save settings'));
			});
		return chatSaveQueue;
	};

	const saveControls = async () => {
		if ($config?.features?.enable_v2_threads || !$chatId || $temporaryChatEnabled) return;
		const loaded = chat?.chat ?? {};
		if (equal(params, loaded.params ?? {}) && equal(chatFiles, loaded.files ?? [])) return;

		const res = await updateChatById(localStorage.token, $chatId, {
			params,
			files: chatFiles
		}).catch((err) => {
			console.error('[controls autosave]', err);
			return null;
		});
		// Refresh the dedupe baseline so a later revert still saves.
		if (res) chat = res;
	};

	const MAX_DRAFT_LENGTH = 5000;
	let saveDraftTimeout: ReturnType<typeof setTimeout> | null = null;
	const getDraftChatId = () => chatIdProp || null;

	const getChatInputDraft = () => ({
		prompt,
		files: files
			.filter((file) => file.type !== 'image')
			.map((file) => ({
				...file,
				user: undefined,
				access_grants: undefined
			})),
		...currentComposerPreferences(),
		toolApprovalMode
	});

	const saveDraft = async (draft: any, chatId: string | null = null, debounce = true) => {
		if (saveDraftTimeout) {
			clearTimeout(saveDraftTimeout);
		}
		if ($config?.features?.enable_v2_threads) return;

		if (draft.prompt !== null && draft.prompt.length < MAX_DRAFT_LENGTH) {
			const key = `chat-input${chatId ? `-${chatId}` : ''}`;
			const write = () => {
				sessionStorage.setItem(key, JSON.stringify(draft));
			};
			if (debounce) {
				saveDraftTimeout = setTimeout(write, 500);
			} else {
				write();
			}
		} else {
			sessionStorage.removeItem(`chat-input${chatId ? `-${chatId}` : ''}`);
		}
	};

	const oauthRedirectHandler = async (
		tool: {
			id: string;
			serverId: string;
			authType?: string | null;
		},
		draft = getChatInputDraft()
	) => {
		await tick();
		saveSessionSelectedModels();
		await saveDraft(draft, null, false);
		initiateOAuthRedirect(tool);
	};

	const clearDraft = async (chatId: string | null = null) => {
		if (saveDraftTimeout) {
			clearTimeout(saveDraftTimeout);
		}
		await sessionStorage.removeItem(`chat-input${chatId ? `-${chatId}` : ''}`);
	};

	const moveChatHandler = async (chatId, folderId) => {
		if (chatId && folderId) {
			const res = await updateChatFolderIdById(localStorage.token, chatId, folderId).catch(
				(error) => {
					toast.error(`${error}`);
					return null;
				}
			);

			if (res) {
				await refreshChatList(localStorage.token, { refreshPinned: true });
				await refreshFolderChatLists();

				toast.success($i18n.t('Chat moved successfully'));
			}
		} else {
			toast.error($i18n.t('Failed to move chat'));
		}
	};

	const archiveChatHandler = async (id: string) => {
		try {
			await archiveChatById(localStorage.token, id);
			initNewChat();
			await goto('/');
			await refreshChatList(localStorage.token, { refreshPinned: true });
			await refreshFolderChatLists();
			toast.success($i18n.t('Chat archived.'));
		} catch (error) {
			console.error('Error archiving chat:', error);
			toast.error($i18n.t('Failed to archive chat.'));
		}
	};

	let showDeleteConfirm = false;

	const confirmWebSearch = async () => {
		const userPrompt = pendingWebSearchPrompt;
		pendingWebSearchPrompt = null;
		webSearchConfirmed = true;

		if (userPrompt !== null) {
			await submitHandler(userPrompt);
		} else {
			webSearchEnabled = true;
		}
	};

	const deleteChatHandler = async (id: string) => {
		showDeleteConfirm = true;
	};

	const confirmDeleteChat = async () => {
		const id = $chatId;
		if (!id) return;

		try {
			const res = await deleteChatById(localStorage.token, id);
			if (res) {
				initNewChat();
				await goto('/');
				await refreshChatList(localStorage.token, { refreshPinned: true });
				allTags.set(await getAllTags(localStorage.token));
				toast.success($i18n.t('Chat deleted.'));
			}
		} catch (error) {
			console.error('Error deleting chat:', error);
			toast.error(`${error}`);
		}
	};
</script>

<svelte:head>
	<!-- LICENSE covers this Open WebUI browser-title identifier.
	Do not alter, remove, obscure, or replace it except as LICENSE permits:
	https://docs.openwebui.com/license. -->
	<title>
		{$settings.showChatTitleInTab !== false && $chatTitle
			? `${$chatTitle.length > 30 ? `${$chatTitle.slice(0, 30)}...` : $chatTitle} / ${$WEBUI_NAME}`
			: `${$WEBUI_NAME}`}
	</title>
</svelte:head>

<audio id="audioElement" style="display: none;"></audio>

{#if getChatVariablesForm(selectedModelIds, chatVariables, $models).conflicts.length > 0}
	<Modal bind:show={showChatVariablesModal} size="md">
		<div>
			<div class="flex justify-between px-4 pt-3 pb-1 dark:text-gray-300">
				<div class="self-center text-sm font-medium">{$i18n.t('Chat Variables')}</div>
				<button
					class="self-center rounded-lg p-1 text-gray-500 transition hover:bg-gray-50 hover:text-gray-700 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-gray-200"
					on:click={() => {
						showChatVariablesModal = false;
					}}
				>
					<XMark className="size-4" />
				</button>
			</div>

			<div class="px-5 pb-4 text-sm text-gray-600 dark:text-gray-300">
				<div class="mb-2 text-xs text-gray-500 dark:text-gray-400">
					{$i18n.t('Selected models define incompatible Chat Variables.')}
				</div>
				<div class="flex flex-col gap-1">
					{#each getChatVariablesForm(selectedModelIds, chatVariables, $models).conflicts as conflict}
						<div class="rounded-lg border border-red-200 px-3 py-2 text-xs dark:border-red-900/60">
							<div class="font-medium text-red-600 dark:text-red-400">{conflict.key}</div>
							<div class="mt-1 text-gray-500 dark:text-gray-400">
								{conflict.modelIds.join(', ')}
							</div>
						</div>
					{/each}
				</div>
			</div>
		</div>
	</Modal>
{:else}
	<InputVariablesModal
		bind:show={showChatVariablesModal}
		title={$i18n.t('Chat Variables')}
		variables={getChatVariablesForm(selectedModelIds, chatVariables, $models).variables}
		onSave={saveChatVariables}
	/>
{/if}

<WebSearchConfirmDialog
	bind:show={showWebSearchConfirm}
	title={$i18n.t('Use Web Search?')}
	message={($config?.features?.web_search_confirmation_content ?? '').trim() !== ''
		? ($config?.features?.web_search_confirmation_content ?? '')
		: $i18n.t('Your query will be sent to the configured web search provider.')}
	confirmLabel={$i18n.t('Continue')}
	cancelLabel={$i18n.t('Cancel')}
	on:confirm={confirmWebSearch}
	on:cancel={() => {
		if (pendingWebSearchPrompt === null) {
			webSearchEnabled = false;
		}
		pendingWebSearchPrompt = null;
	}}
/>

<DeleteConfirmDialog
	bind:show={showDeleteConfirm}
	title={$i18n.t('Delete chat?')}
	on:confirm={() => {
		confirmDeleteChat();
	}}
>
	<div class=" text-sm text-gray-500 flex-1 line-clamp-3">
		{$i18n.t('This will delete')} <span class="  font-normal">{$chatTitle}</span>.
	</div>
</DeleteConfirmDialog>

<EventConfirmDialog
	bind:show={showEventConfirmation}
	title={eventConfirmationTitle}
	message={eventConfirmationMessage}
	input={eventConfirmationInput}
	inputPlaceholder={eventConfirmationInputPlaceholder}
	inputValue={eventConfirmationInputValue}
	inputType={eventConfirmationInputType}
	inputOptions={eventConfirmationInputOptions}
	on:confirm={(e) => {
		if (eventConfirmationInput) {
			eventCallback(e.detail);
		} else if (e.detail) {
			eventCallback(e.detail);
		} else {
			eventCallback(true);
		}
	}}
	on:cancel={() => {
		eventCallback(false);
	}}
/>

<div
	class="{embedded
		? 'h-full'
		: 'h-screen max-h-[100dvh]'} transition-width duration-200 ease-in-out {$showSidebar &&
	!embedded
		? '  md:max-w-[calc(100%-var(--sidebar-width))]'
		: ' '} w-full max-w-full min-w-0 flex flex-col"
	id={chatContainerId}
>
	{#if !loading}
		<div in:fade={{ duration: 50 }} class="w-full h-full flex flex-col">
			{#if !embedded && $selectedFolder && $selectedFolder?.meta?.background_image_url}
				<div
					class="absolute top-0 left-0 w-full h-full bg-cover bg-center bg-no-repeat"
					style="background-image: url({$selectedFolder?.meta?.background_image_url})  "
				/>

				<div
					class="absolute top-0 left-0 w-full h-full bg-linear-to-t from-white to-white/85 dark:from-gray-900 dark:to-gray-900/90 z-0"
				/>
			{:else if !embedded && ($settings?.backgroundImageUrl ?? $config?.license_metadata?.background_image_url ?? null)}
				<div
					class="absolute top-0 left-0 w-full h-full bg-cover bg-center bg-no-repeat"
					style="background-image: url({$settings?.backgroundImageUrl ??
						$config?.license_metadata?.background_image_url})  "
				/>

				<div
					class="absolute top-0 left-0 w-full h-full bg-linear-to-t from-white to-white/85 dark:from-gray-900 dark:to-gray-900/90 z-0"
				/>
			{/if}

			<div class="w-full h-full flex">
				<div class="h-full flex relative max-w-full min-w-0 flex-1 flex-col">
					<FilesOverlay show={dragged} />
					{#if embedded}
						<div
							class="h-10 shrink-0 flex items-center justify-between gap-2 border-b border-gray-50/80 px-3 text-gray-700 dark:border-gray-850/40 dark:text-gray-200"
						>
							<div class="flex min-w-0 items-center gap-2">
								<EmbeddedChatHistoryDropdown
									title={embeddedHeaderTitle}
									chats={embeddedChats}
									canCreateNew={!!onNewEmbeddedChat &&
										Object.keys(history?.messages ?? {}).length > 0}
									{loading}
									onNewChat={onNewEmbeddedChat}
									onSelectChat={onSelectEmbeddedChat}
									onDeleteChat={onDeleteEmbeddedChat}
								/>
							</div>
							<Tooltip content={$i18n.t('Close')} placement="bottom">
								<button
									type="button"
									class="rounded-md p-1 text-gray-500 transition hover:text-gray-900 dark:hover:text-white"
									on:click={() => onCloseEmbedded?.()}
									aria-label={$i18n.t('Close')}
								>
									<XMark className="size-4" strokeWidth="2" />
								</button>
							</Tooltip>
						</div>
					{:else}
						<Navbar
							shareThreadId={threadPage?.thread_id ?? ''}
							bind:this={navbarElement}
							{readOnly}
							chat={{
								id: $chatId,
								chat: {
									title: $chatTitle,
									models: selectedModels,
									system: $settings.system ?? undefined,
									params: params,
									history: history,
									timestamp: Date.now()
								},
								meta: $chatId ? (chat?.meta ?? {}) : {}
							}}
							{history}
							title={$chatTitle}
							shareEnabled={!!history.currentId}
							{initNewChat}
							scrollToTop={!isNearTop ? scrollToTop : null}
							{archiveChatHandler}
							{deleteChatHandler}
							{moveChatHandler}
							onSaveTempChat={async () => {
								try {
									if (!history?.currentId || !Object.keys(history.messages).length) {
										toast.error($i18n.t('No conversation to save'));
										return;
									}
									const messages = createMessagesList(history, history.currentId);
									const title =
										messages.find((m) => m.role === 'user')?.content ?? $i18n.t('New Chat');

									const savedChat = await createNewChat(
										localStorage.token,
										{
											id: uuidv4(),
											title: title.length > 50 ? `${title.slice(0, 50)}...` : title,
											models: selectedModels,
											params: params,
											history: history,
											messages: messages,
											timestamp: Date.now()
										},
										null,
										chatVariables ?? null,
										// [Gradient] Persist the independent assistant binding.
										$activeAssistantId ? { assistant_id: $activeAssistantId } : null
									);

									if (savedChat) {
										temporaryChatEnabled.set(false);
										chatId.set(savedChat.id);
										await refreshChatList(localStorage.token);

										await goto(`/c/${savedChat.id}`);
										toast.success($i18n.t('Conversation saved successfully'));
									}
								} catch (error) {
									console.error('Failed to save temporary chat:', error);
									toast.error($i18n.t('Failed to save conversation'));
								}
							}}
						/>
					{/if}
					<div id="chat-pane" class="flex flex-col flex-auto z-10 w-full @container overflow-auto">
						{#if ($settings?.landingPageMode === 'chat' && !$selectedFolder) || createMessagesList(history, history.currentId).length > 0}
							<!-- [Gradient] Top-fade and feedback overlay share this wrapper. -->
							<div class="relative flex flex-col flex-auto h-0 min-h-0 w-full max-w-full">
								<div
									class=" pb-2.5 flex flex-col justify-between w-full flex-auto overflow-auto h-0 max-w-full z-10 scrollbar-hidden"
									id="messages-container"
									bind:this={messagesContainerElement}
									on:scroll={handleResponseScroll}
								>
									<div class=" h-full w-full flex flex-col">
										{#if $config?.features?.enable_v2_threads && threadPage?.next_cursor}
											<button
												class="mx-auto mt-18 block text-sm"
												disabled={loadingOlderThread}
												on:click={loadOlderThread}
											>
												{$i18n.t('Load older messages')}
											</button>
										{/if}
										<Messages
											bind:this={messagesRef}
											chatId={$chatId}
											user={chatOwner ?? $user}
											{readOnly}
											bind:history
											bind:autoScroll
											bind:prompt
											setInputText={(text) => {
												messageInput?.setText(text);
											}}
											bind:selectedModels
											{atSelectedModel}
											className={embedded ? 'h-full flex pt-4' : 'h-full flex pt-18'}
											{sendMessage}
											{showMessage}
											{submitMessage}
											{continueResponse}
											{regenerateResponse}
											{switchThreadVersion}
											{editThreadMessage}
											allowRegenerate={!(
												readOnly ||
												switchingThread ||
												generating ||
												generationController ||
												regeneratingThread ||
												taskIds?.length
											)}
											{mergeResponses}
											{chatActionHandler}
											{addMessages}
											{onToolCallResolved}
											allowDelete={!$config?.features?.enable_v2_threads &&
												!(generating || taskIds?.length)}
											forkHandler={handleForkChat}
											topPadding={!embedded}
											topSpacing={true}
											bottomPadding={files.length > 0}
											{onSelect}
											{onInsertToNote}
										/>
									</div>
								</div>

								<FeedbackButton />
							</div>

							<ConversationFeedback
								chatId={$chatId}
								assistantMessageCount={createMessagesList(history, history.currentId).filter(
									(m) => m.role === 'assistant'
								).length}
							/>

							{#if readOnly}
								<div class="pb-6 z-10">
									<div class="text-xs text-gray-400 dark:text-gray-500 text-center">
										{$i18n.t('Read only')}
									</div>
								</div>
							{:else}
								<div
									id={embedded ? messageInputDropzoneId : undefined}
									class=" pb-2 {dragged ? 'z-0' : 'z-10'}"
								>
									<!-- [Gradient] Bind this chat's external connection selection. -->
									<MessageInput
										bind:this={messageInput}
										{composerSession}
										agentRouted={isAgentRouted()}
										{history}
										{taskIds}
										bind:selectedModels
										bind:files
										bind:prompt
										bind:autoScroll
										bind:selectedToolIds
										bind:selectedToolSourceIds
										bind:selectedSkillIds
										bind:selectedFilterIds
										bind:imageGenerationEnabled
										bind:codeInterpreterEnabled
										bind:documentWriterEnabled
										bind:workspaceEnabled
										{pendingOAuthTools}
										{oauthRedirectHandler}
										bind:liveDocumentsState
										bind:liveMailState
										bind:webSearchEnabled
										bind:atSelectedModel
										bind:showCommands
										bind:dragged
										dropzoneId={messageInputDropzoneId}
										chatId={$chatId}
										contextUsage={composerContextUsage}
										{contextCompactionEnabled}
										{embedded}
										compactHandler={handleManualCompact}
										statusHandler={handleStatusCommand}
										forkHandler={handleForkChat}
										{toolApprovalMode}
										onToolApprovalModeChange={handleToolApprovalModeChange}
										{generating}
										{stopResponse}
										{createMessagePair}
										{onUpload}
										{onUpdate}
										messageQueue={$chatRequestQueues[$chatId] ?? []}
										{chatTasks}
										askUser={savedAskUserPrompt ?? socketAskUserPrompt}
										onQueueSendNow={sendQueuedMessageNow}
										onQueueEdit={editQueuedMessage}
										onQueueDelete={deleteQueuedMessage}
										onChange={(data: any) => {
											if (!$temporaryChatEnabled) {
												saveDraft(data, getDraftChatId());
											}
										}}
										onWebSearchToggle={handleWebSearchToggle}
										on:chatVariables={() => {
											showChatVariablesModal = true;
										}}
										on:submit={async (e) => {
											clearDraft(getDraftChatId());
											if (e.detail || files.length > 0) {
												await tick();

												submitHandler(withSelectedText(e.detail));
											}
										}}
									/>

									<div
										class="absolute bottom-1 text-xs text-gray-500 text-center line-clamp-1 right-0 left-0"
									>
										<!-- {$i18n.t('LLMs can make mistakes. Verify important information.')} -->
									</div>
								</div>
							{/if}
						{:else if embedded}
							<div class="flex h-full min-h-0 flex-col justify-end">
								{#if suggestedPrompts.length > 0}
									<div class="flex flex-1 items-end px-5 pb-8">
										<div class="w-full">
											<div class="mb-2 text-[0.75rem] text-gray-300 dark:text-gray-700">
												{$i18n.t('Suggested prompts')}
											</div>
											<div class="flex flex-col">
												{#each suggestedPrompts as suggestion}
													<button
														type="button"
														class="flex min-h-8 w-full items-center justify-between py-1 text-left text-[0.8125rem] leading-5 text-gray-500 transition hover:text-gray-700 dark:text-gray-500 dark:hover:text-gray-300"
														on:click={async () => {
															await tick();
															await submitHandler(withSelectedText(suggestion));
														}}
													>
														<span class="min-w-0 truncate">{suggestion}</span>
													</button>
												{/each}
											</div>
										</div>
									</div>
								{/if}
								<div id={embedded ? messageInputDropzoneId : undefined} class="pb-2 z-10">
									<!-- [Gradient] Bind this chat's external connection selection. -->
									<MessageInput
										bind:this={messageInput}
										{composerSession}
										{history}
										{taskIds}
										bind:selectedModels
										bind:files
										bind:prompt
										bind:autoScroll
										bind:selectedToolIds
										bind:selectedToolSourceIds
										bind:selectedSkillIds
										bind:selectedFilterIds
										bind:imageGenerationEnabled
										bind:codeInterpreterEnabled
										bind:workspaceEnabled
										{pendingOAuthTools}
										bind:documentWriterEnabled
										{oauthRedirectHandler}
										bind:liveDocumentsState
										bind:liveMailState
										bind:webSearchEnabled
										bind:atSelectedModel
										bind:showCommands
										bind:dragged
										dropzoneId={messageInputDropzoneId}
										chatId={$chatId}
										contextUsage={composerContextUsage}
										{contextCompactionEnabled}
										{embedded}
										compactHandler={handleManualCompact}
										statusHandler={handleStatusCommand}
										forkHandler={handleForkChat}
										{toolApprovalMode}
										onToolApprovalModeChange={handleToolApprovalModeChange}
										{generating}
										{stopResponse}
										{createMessagePair}
										{onUpload}
										{onUpdate}
										messageQueue={$chatRequestQueues[$chatId] ?? []}
										{chatTasks}
										askUser={savedAskUserPrompt ?? socketAskUserPrompt}
										onQueueSendNow={sendQueuedMessageNow}
										onQueueEdit={editQueuedMessage}
										onQueueDelete={deleteQueuedMessage}
										onChange={(data: any) => {
											if (!$temporaryChatEnabled) {
												saveDraft(data, getDraftChatId());
											}
										}}
										onWebSearchToggle={handleWebSearchToggle}
										on:chatVariables={() => {
											showChatVariablesModal = true;
										}}
										on:submit={async (e) => {
											clearDraft(getDraftChatId());
											if (e.detail || files.length > 0) {
												await tick();
												submitHandler(withSelectedText(e.detail));
											}
										}}
									/>
								</div>
							</div>
						{:else}
							<div class="relative flex items-center h-full">
								<!-- [Gradient] Bind this chat's external connection selection. -->
								<Placeholder
									{history}
									bind:selectedModels
									bind:messageInput
									bind:files
									bind:prompt
									bind:autoScroll
									bind:selectedToolIds
									bind:selectedToolSourceIds
									bind:selectedSkillIds
									bind:selectedFilterIds
									bind:imageGenerationEnabled
									bind:codeInterpreterEnabled
									bind:documentWriterEnabled
									bind:liveDocumentsState
									bind:liveMailState
									bind:workspaceEnabled
									bind:webSearchEnabled
									bind:atSelectedModel
									bind:showCommands
									bind:dragged
									{toolApprovalMode}
									onToolApprovalModeChange={handleToolApprovalModeChange}
									{pendingOAuthTools}
									{oauthRedirectHandler}
									{stopResponse}
									{createMessagePair}
									{onSelect}
									{onUpload}
									{onUpdate}
									messageQueue={$chatRequestQueues[$chatId] ?? []}
									askUser={savedAskUserPrompt ?? socketAskUserPrompt}
									onQueueSendNow={sendQueuedMessageNow}
									onQueueEdit={editQueuedMessage}
									onQueueDelete={deleteQueuedMessage}
									onWebSearchToggle={handleWebSearchToggle}
									on:chatVariables={() => {
										showChatVariablesModal = true;
									}}
									onChange={(data: any) => {
										if (!$temporaryChatEnabled) {
											saveDraft(data, getDraftChatId());
										}
									}}
									on:submit={async (e) => {
										clearDraft();
										if (e.detail || files.length > 0) {
											await tick();
											submitHandler(withSelectedText(e.detail));
										}
									}}
								/>

								<FeedbackButton />
							</div>
						{/if}
					</div>
				</div>

				{#if !embedded}
					<ChatControls
						bind:history
						bind:chatFiles
						bind:params
						bind:files
						chatId={$chatId}
						chatUser={chatOwner}
						modelId={selectedModelIds?.at(0) ?? null}
						models={selectedModelIds.reduce((a, e, i, arr) => {
							const model = $models.find((m) => m.id === e);
							if (model) {
								return [...a, model];
							}
							return a;
						}, [])}
						submitPrompt={submitHandler}
						{stopResponse}
						{showMessage}
						{eventTarget}
						{codeInterpreterEnabled}
					/>
				{/if}
			</div>
		</div>
	{:else if loading}
		<div class=" flex items-center justify-center h-full w-full">
			<div class="m-auto">
				<Spinner className="size-5" />
			</div>
		</div>
	{/if}
</div>

<!-- RAG Filter Panel -->

<style>
	::-webkit-scrollbar {
		height: 0.5rem;
		width: 0.5rem;
	}
</style>
