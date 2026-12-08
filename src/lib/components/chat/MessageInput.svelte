<script lang="ts">
	import { page } from '$app/stores';
	import MailSearch from '$lib/components/icons/MailSearch.svelte';
	import { overflowFade } from '$lib/utils/overflowFade'; // [Gradient]
	import TaskList from './Messages/ResponseMessage/TaskList.svelte';
	// [Gradient] The composer reads effective capabilities; assistant identity has its own chip.
	import { effectiveModels as models, activeAssistant } from '$lib/stores/assistant';
	import { selectAssistant } from '$lib/utils/assistantSelection';
	import { isAssistant, isLLM, urlChoosesLLM } from '$lib/utils/assistants';
	import AssistantChip from './AssistantChip.svelte';
	import DOMPurify from 'dompurify';
	import { toast } from 'svelte-sonner';

	import { marked } from 'marked';
	import { DOMParser } from 'prosemirror-model';
	import { Selection, TextSelection } from 'prosemirror-state';
	import { v4 as uuidv4 } from 'uuid';
	import dayjs from '$lib/dayjs';
	import duration from 'dayjs/plugin/duration';
	import relativeTime from 'dayjs/plugin/relativeTime';

	dayjs.extend(duration);
	dayjs.extend(relativeTime);

	import { onMount, tick, getContext, createEventDispatcher } from 'svelte';
	import type {
		ChatAttachment,
		ChatDraft,
		ChatInputCallbacks,
		AskUserPrompt
	} from '$lib/types/chatAttachment';

	import {
		createPicker,
		initialize as initializeGooglePicker
	} from '$lib/utils/google-drive-picker';
	import {
		connectLiveSource,
		attachPickedDocument,
		attachErrorMessage,
		liveConnections,
		liveGranted,
		liveGrants,
		matchingPickerConnection,
		prefetchLiveConnections,
		relinkPrompt
	} from '$lib/utils/live-connections';
	import { isPending } from '$lib/utils/messageQueue';
	import { enableLiveFamily } from '$lib/apis/cloudSync';
	import {
		beginBusinessDocumentPicker,
		prepareBusinessDocumentPicker
	} from '$lib/utils/onedrive-file-picker';
	import { KokoroWorker } from '$lib/workers/KokoroWorker';

	const dispatch = createEventDispatcher();

	import {
		type Model,
		mobile,
		settings,
		models as rawModels,
		config,
		showCallOverlay,
		tools,
		skills,
		toolServers,
		terminalServers,
		user as _user,
		showControls,
		showSettings,
		showFileNavDir,
		selectedTerminalId,
		TTSWorker,
		temporaryChatEnabled
	} from '$lib/stores';

	import {
		convertHeicToJpeg,
		compressImage,
		createMessagesList,
		extractContentFromFile,
		extractCurlyBraceWords,
		extractInputVariables,
		getAge,
		getCurrentDateTime,
		getFormattedDate,
		getFormattedTime,
		getUsageTokenCount,
		getUserPosition,
		getUserTimezone,
		getWeekday
	} from '$lib/utils';
	import { hasFeatureAccess, isFeatureEnabled } from '$lib/utils/features';
	import { TOOL_OFF_DESCRIPTION, toolStateLabel, type LiveToolState } from '$lib/utils/toolState';
	import { uploadFile } from '$lib/apis/files';
	import { getCwd, uploadToTerminal } from '$lib/apis/terminal';
	import { generateAutoCompletion } from '$lib/apis';
	import { getChatById } from '$lib/apis/chats';
	import { getFolderById } from '$lib/apis/folders';
	import { getNoteById } from '$lib/apis/notes';
	import { getSessionUser } from '$lib/apis/auths';

	import { WEBUI_API_BASE_URL, PASTED_TEXT_CHARACTER_LIMIT } from '$lib/constants';
	import { matchKeybinding, Shortcut } from '$lib/shortcuts';

	import { getSuggestionRenderer } from '../common/RichTextInput/suggestions';

	// [Gradient] Refresh connection availability per chat and when the menu opens.
	import { getToolSources, availableToolSourceIds, type ToolSource } from '$lib/apis/toolSources';
	import InputMenu from './MessageInput/InputMenu.svelte';
	import VoiceRecording from './MessageInput/VoiceRecording.svelte';
	import ModelSelector from './ModelSelector.svelte';

	import ToolServersModal from './ToolServersModal.svelte';
	import SkillsModal from './SkillsModal.svelte';

	import RichTextInput from '../common/RichTextInput.svelte';
	import Tooltip from '../common/Tooltip.svelte';
	import { getActiveSide, getHistorySide } from '$lib/utils/dataSeparation';
	import FileItem from '../common/FileItem.svelte';
	import Image from '../common/Image.svelte';
	import Spinner from '../common/Spinner.svelte';

	import XMark from '../icons/XMark.svelte';
	import GlobeAlt from '../icons/GlobeAlt.svelte';
	import Photo from '../icons/Photo.svelte';
	import Wrench from '../icons/Wrench.svelte';
	import Cube from '../icons/Cube.svelte';
	import Sparkles from '../icons/Sparkles.svelte';
	import Mic from '../icons/Mic.svelte';

	import InputVariablesModal from './MessageInput/InputVariablesModal.svelte';
	import Voice from '../icons/Voice.svelte';
	import TerminalMenu from './MessageInput/TerminalMenu.svelte';
	import PlusAlt from '../icons/PlusAlt.svelte';
	import Terminal from '../icons/Terminal.svelte';
	import Document from '../icons/Document.svelte';
	// [Gradient] Icons for items pinned from the "+" menu.
	import Clip from '../icons/Clip.svelte';
	import Camera from '../icons/Camera.svelte';
	import Link from '../icons/Link.svelte';
	import PageEdit from '../icons/PageEdit.svelte';
	import CommandLine from '../icons/CommandLine.svelte';
	// [Gradient] One list of "+" menu items drives the composer bar; meetings can be pinned.
	import { meetingsAvailable } from '$lib/components/meetings/availability';
	import {
		barItemIds,
		inputItemOrder,
		itemState,
		normalizePins,
		usedItemIds
	} from './MessageInput/inputItems';
	import FolderOpen from '../icons/FolderOpen.svelte';
	import ClockRotateRight from '../icons/ClockRotateRight.svelte';
	import DocumentArrowUp from '../icons/DocumentArrowUp.svelte';
	import GoogleDrive from '../icons/GoogleDrive.svelte';
	import OneDrive from '../icons/OneDrive.svelte';
	import OneDriveSearch from '../icons/OneDriveSearch.svelte';

	import CommandSuggestionList from './MessageInput/CommandSuggestionList.svelte';
	import Knobs from '../icons/Knobs.svelte';
	import ValvesModal from '../workspace/common/ValvesModal.svelte';
	import AskUserCard from './AskUserCard.svelte';
	import { goto } from '$app/navigation';
	import InputModal from '../common/InputModal.svelte';
	import Expand from '../icons/Expand.svelte';
	import QueuedMessageItem from './MessageInput/QueuedMessageItem.svelte';

	const i18n = getContext<import('svelte/store').Writable<import('i18next').i18n>>('i18n');

	type UploadTerminal = {
		id?: string;
		url?: string;
		key?: string;
		enabled?: boolean;
		config?: { chat_uploads?: string };
		[key: string]: unknown;
	};

	export let onUpload: ChatInputCallbacks['onUpload'] = () => {};
	export let onChange: (draft: ChatDraft) => void = () => {};
	// When non-null, restricts the InputMenu (the `+` button menu) to
	// only the listed item keys. Forwarded to InputMenu unchanged.
	// Default null preserves upstream behavior.
	export let inputMenuRestrictTo: string[] | null = null;
	export let onWebSearchToggle: ChatInputCallbacks['onWebSearchToggle'] = () => {};

	export let createMessagePair: ChatInputCallbacks['createMessagePair'];
	export let stopResponse: ChatInputCallbacks['stopResponse'];
	export let compactHandler: () => void = () => {};
	export let statusHandler: () => void = () => {};
	export let forkHandler: () => void = () => {};
	export let chatId = '';
	// [Gradient] Changes whenever Chat loads a chat's composer state (new chat or another chat).
	export let composerSession = 0;
	export let contextUsage = null;
	export let contextCompactionEnabled = false;
	export let embedded = false;

	export let autoScroll = false;
	export let generating = false;
	export let uploadPending = false;

	export let atSelectedModel: Model | undefined = undefined;
	export let selectedModels: string[]; // [Gradient] Independent LLM ids, including assistant defaults.

	let selectedModelIds = [];
	$: selectedModelIds = atSelectedModel !== undefined ? [atSelectedModel.id] : selectedModels;
	$: hasChatVariables = selectedModelIds.some(
		(modelId) =>
			($models.find((model) => model.id === modelId)?.info?.meta?.chat_variables_schema?.fields
				?.length ?? 0) > 0
	);

	export let history;
	export let taskIds = null;
	export let askUser: AskUserPrompt = {
		show: false,
		questions: [],
		allowOther: true,
		timeoutMs: null,
		onConfirm: () => {},
		onCancel: () => {}
	};

	// [Gradient] True when this chat routes to the agent service, which owns
	// retrieval — hides per-file retrieval controls that would be no-ops there.
	export let agentRouted = false;

	// [Gradient] The picker shows whenever there is anything to pick, including
	// single-model tenants — it also hosts model info, set-as-default and the pin
	// toggle. Assistants are excluded here exactly as they are in ModelSelector.
	$: pickerModels = ($rawModels ?? []).filter(isLLM);
	$: isActive =
		!askUser?.show &&
		((taskIds && taskIds.length > 0) ||
			(history.currentId && history.messages[history.currentId]?.done != true) ||
			generating);
	$: canToggleTemporary =
		!embedded &&
		!chatId &&
		$_user?.role === 'user' &&
		($_user?.permissions?.chat?.temporary ?? true) &&
		!($_user?.permissions?.chat?.temporary_enforced ?? false);

	export let prompt = '';
	export let files: ChatAttachment[] = [];

	export let selectedToolIds: string[] = [];
	// [Gradient] External connections are selected per chat.
	export let selectedToolSourceIds: string[] = [];
	let externalConnections: ToolSource[] = [];
	let externalConnectionsLoaded = false;
	let externalConnectionsRequest = 0;
	let connectionsMounted = false;
	async function refreshExternalConnections(): Promise<ToolSource[]> {
		const request = ++externalConnectionsRequest;
		externalConnectionsLoaded = false;
		const sources = agentRouted ? await getToolSources(localStorage.token).catch(() => []) : [];
		if (request !== externalConnectionsRequest) return sources;
		externalConnections = sources;
		externalConnectionsLoaded = true;
		return sources;
	}
	onMount(() => {
		connectionsMounted = true;
	});
	$: if (connectionsMounted) {
		composerSession;
		agentRouted;
		void refreshExternalConnections();
	}
	$: if (externalConnectionsLoaded) {
		const available = availableToolSourceIds(selectedToolSourceIds, externalConnections);
		if (available.join() !== selectedToolSourceIds.join()) selectedToolSourceIds = available;
	}

	export let selectedSkillIds: string[] = [];
	export let selectedFilterIds: string[] = [];

	export let imageGenerationEnabled = false;
	export let liveDocumentsState: LiveToolState = 'off';
	export let liveMailState: LiveToolState = 'off';
	export let webSearchEnabled = false;
	export let codeInterpreterEnabled = false;
	export let documentWriterEnabled = true;
	export let workspaceEnabled = false;
	export let toolApprovalMode = 'full';
	export let onToolApprovalModeChange: ChatInputCallbacks['onToolApprovalModeChange'] = () => {};

	export let pendingOAuthTools: {
		id: string;
		name?: string;
		serverId: string;
		authType?: string | null;
	}[] = [];
	export let oauthRedirectHandler: ChatInputCallbacks['oauthRedirectHandler'] = () => {};

	let showTerminalMenu = false;

	export let messageQueue: { id: string; prompt: string; files: ChatAttachment[] }[] = [];
	export let onQueueSendNow: (id: string) => void = () => {};
	export let onQueueEdit: (id: string) => void = () => {};
	export let onQueueDelete: (id: string) => void = () => {};
	export let onUpdate: (data?: { file?: ChatAttachment }) => void = () => {};
	export let chatTasks = [];

	let inputContent = null;

	let showInputVariablesModal = false;
	let inputVariablesModalCallback: (variableValues: Record<string, unknown>) => void = () => {};
	let inputVariables = {};
	let inputVariableValues = {};

	let showValvesModal = false;
	let showStatusPanel = false;
	let copiedStatusChatId = false;
	let selectedValvesType = 'tool'; // 'tool' or 'function'
	let selectedValvesItemId = null;
	let integrationsMenuCloseOnOutsideClick = true;

	$: if (!showValvesModal) {
		integrationsMenuCloseOnOutsideClick = true;
	}

	let chatInputDraft: ChatDraft;
	$: chatInputDraft = {
		prompt,
		files: files
			.filter((file) => file.type !== 'image')
			.map((file) => {
				return {
					...file,
					user: undefined,
					access_grants: undefined
				};
			}),
		selectedToolIds,
		selectedSkillIds,
		selectedFilterIds,
		imageGenerationEnabled,
		webSearchEnabled,
		liveDocumentsState,
		liveMailState,
		codeInterpreterEnabled,
		documentWriterEnabled,
		workspaceEnabled,
		toolApprovalMode
	};

	$: onChange(chatInputDraft);

	const inputVariableHandler = async (text: string): Promise<string> => {
		inputVariables = extractInputVariables(text);

		// No variables? return the original text immediately.
		if (Object.keys(inputVariables).length === 0) {
			return text;
		}

		// Show modal and wait for the user's input.
		showInputVariablesModal = true;
		return await new Promise<string>((resolve) => {
			inputVariablesModalCallback = (variableValues) => {
				inputVariableValues = { ...inputVariableValues, ...variableValues };
				replaceVariables(inputVariableValues);
				showInputVariablesModal = false;
				resolve(text);
			};
		});
	};

	const textVariableHandler = async (text: string) => {
		if (text.includes('{{CLIPBOARD}}')) {
			const clipboardText = await navigator.clipboard.readText().catch(() => {
				toast.error($i18n.t('Failed to read clipboard contents'));
				return '{{CLIPBOARD}}';
			});

			const clipboardItems = await navigator.clipboard.read().catch((err) => {
				console.error('Failed to read clipboard items:', err);
				return [];
			});

			for (const item of clipboardItems) {
				for (const type of item.types) {
					if (type.startsWith('image/')) {
						const blob = await item.getType(type);
						const file = new File([blob], `clipboard-image.${type.split('/')[1]}`, {
							type: type
						});

						inputFilesHandler([file]);
					}
				}
			}

			text = text.replaceAll('{{CLIPBOARD}}', clipboardText.replaceAll('\r\n', '\n'));
		}

		if (text.includes('{{USER_LOCATION}}')) {
			let location;
			try {
				location = await getUserPosition();
			} catch {
				toast.error($i18n.t('Location access not allowed'));
				location = 'LOCATION_UNKNOWN';
			}
			text = text.replaceAll('{{USER_LOCATION}}', String(location));
		}

		const sessionUser = await getSessionUser(localStorage.token);

		if (text.includes('{{USER_NAME}}')) {
			const name = sessionUser?.name || 'User';
			text = text.replaceAll('{{USER_NAME}}', name);
		}

		if (text.includes('{{USER_EMAIL}}')) {
			const email = sessionUser?.email || '';

			if (email) {
				text = text.replaceAll('{{USER_EMAIL}}', email);
			}
		}

		if (text.includes('{{USER_BIO}}')) {
			const bio = sessionUser?.bio || '';

			if (bio) {
				text = text.replaceAll('{{USER_BIO}}', bio);
			}
		}

		if (text.includes('{{USER_GENDER}}')) {
			const gender = sessionUser?.gender || '';

			if (gender) {
				text = text.replaceAll('{{USER_GENDER}}', gender);
			}
		}

		if (text.includes('{{USER_BIRTH_DATE}}')) {
			const birthDate = sessionUser?.date_of_birth || '';

			if (birthDate) {
				text = text.replaceAll('{{USER_BIRTH_DATE}}', birthDate);
			}
		}

		if (text.includes('{{USER_AGE}}')) {
			const birthDate = sessionUser?.date_of_birth || '';

			if (birthDate) {
				// calculate age using date
				const age = getAge(birthDate);
				text = text.replaceAll('{{USER_AGE}}', age);
			}
		}

		if (text.includes('{{USER_LANGUAGE}}')) {
			const language = localStorage.getItem('locale') || 'en-US';
			text = text.replaceAll('{{USER_LANGUAGE}}', language);
		}

		if (text.includes('{{CURRENT_DATE}}')) {
			const date = getFormattedDate();
			text = text.replaceAll('{{CURRENT_DATE}}', date);
		}

		if (text.includes('{{CURRENT_TIME}}')) {
			const time = getFormattedTime();
			text = text.replaceAll('{{CURRENT_TIME}}', time);
		}

		if (text.includes('{{CURRENT_DATETIME}}')) {
			const dateTime = getCurrentDateTime();
			text = text.replaceAll('{{CURRENT_DATETIME}}', dateTime);
		}

		if (text.includes('{{CURRENT_TIMEZONE}}')) {
			const timezone = getUserTimezone();
			text = text.replaceAll('{{CURRENT_TIMEZONE}}', timezone);
		}

		if (text.includes('{{CURRENT_WEEKDAY}}')) {
			const weekday = getWeekday();
			text = text.replaceAll('{{CURRENT_WEEKDAY}}', weekday);
		}

		return text;
	};

	const replaceVariables = (variables: Record<string, unknown>) => {
		// [Gradient] GRA-219: prompt variables can contain user or document content.

		const chatInput = document.getElementById('chat-input');

		if (chatInput) {
			chatInputElement.replaceVariables(variables);
			focus();
		}
	};

	export const focus = (options: { preventScroll?: boolean } = {}) => {
		chatInputElement?.focus(options);
	};

	export const setText = async (text?: string, cb?: (text: string) => void) => {
		const chatInput = document.getElementById('chat-input');

		if (chatInput) {
			if (text !== '') {
				text = await textVariableHandler(text || '');
			}

			chatInputElement?.setText(text);
			if (!$showCallOverlay) {
				focus();
			}

			if (text !== '') {
				text = await inputVariableHandler(text);
			}

			await tick();
			if (cb) await cb(text);
		}
	};

	export const showStatus = async () => {
		showStatusPanel = true;
		await tick();
		focus({ preventScroll: true });
	};

	const formatTokenCount = (value: number) => {
		if (value >= 1_000_000) return `${trimNumber(value / 1_000_000)}m`;
		if (value >= 1_000) return `${trimNumber(value / 1_000)}k`;
		return String(value ?? 0);
	};

	const trimNumber = (value: number) =>
		value >= 10 ? String(Math.round(value)) : value.toFixed(1).replace(/\.0$/, '');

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

	const getLocalContextUsage = () => {
		if (!history?.currentId) {
			return null;
		}

		const messages = createMessagesList(history, history.currentId);
		if (!messages.length) {
			return null;
		}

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
		let estimatedTokens = estimateTokens($settings?.system ?? '');
		let hasUsageCheckpoint = false;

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
			threshold: null,
			percent: null,
			source: 'estimated'
		};
	};

	const copyStatusChatId = async () => {
		if (!chatId) return;
		await navigator.clipboard.writeText(chatId);
		copiedStatusChatId = true;
		setTimeout(() => {
			copiedStatusChatId = false;
		}, 1600);
	};

	$: statusContextUsage = contextUsage ?? getLocalContextUsage();
	$: contextHasThreshold = Number(statusContextUsage?.threshold) > 0;
	$: contextPercent = contextHasThreshold
		? Math.max(0, Math.round(statusContextUsage?.percent ?? 0))
		: null;
	$: contextTokens = formatTokenCount(
		statusContextUsage?.estimated_tokens || statusContextUsage?.tokens || 0
	);
	$: contextValue = statusContextUsage
		? contextHasThreshold
			? `${contextPercent}% ${contextTokens}/${formatTokenCount(statusContextUsage.threshold)}`
			: `${contextTokens} ${$i18n.t('tokens')}`
		: $i18n.t('unknown');
	$: contextBarPercent = contextHasThreshold ? Math.min(contextPercent, 100) : 0;

	const getCommand = () => {
		const chatInput = document.getElementById('chat-input');
		let word = '';

		if (chatInput) {
			word = chatInputElement?.getWordAtDocPos();
		}

		return word;
	};

	const replaceCommandWithText = (text) => {
		const chatInput = document.getElementById('chat-input');
		if (!chatInput) return;

		chatInputElement?.replaceCommandWithText(text);
	};

	const temporaryHandler = async () => {
		if (!canToggleTemporary) return;

		if (($settings?.temporaryChatByDefault ?? false) && $temporaryChatEnabled) {
			await temporaryChatEnabled.set(null);
		} else {
			await temporaryChatEnabled.set(!$temporaryChatEnabled);
		}

		if (location.pathname !== '/') {
			await goto('/');
		}

		if ($temporaryChatEnabled) {
			window.history.replaceState(null, '', '?temporary-chat=true');
		} else {
			window.history.replaceState(null, '', location.pathname);
		}
	};

	const insertTextAtCursor = async (text: string) => {
		const chatInput = document.getElementById('chat-input');
		if (!chatInput) return;

		text = await textVariableHandler(text);

		if (command) {
			replaceCommandWithText(text);
		} else {
			chatInputElement?.insertContent(text);
		}

		await tick();
		text = await inputVariableHandler(text);
		await tick();

		const chatInputContainer = document.getElementById('chat-input-container');
		if (chatInputContainer) {
			chatInputContainer.scrollTop = chatInputContainer.scrollHeight;
		}

		await tick();
		if (chatInput) {
			focus({ preventScroll: true });
			chatInput.dispatchEvent(new Event('input'));

			const words = extractCurlyBraceWords(prompt);

			if (words.length > 0) {
				await tick();
			} else {
				chatInput.scrollTop = chatInput.scrollHeight;
			}
		}
	};

	const replaceSlashRangeWithPrompt = async (editor, range, text: string) => {
		text = await textVariableHandler(text);

		const { state, view } = editor;
		let tr = state.tr;

		if ($settings?.insertPromptAsRichText ?? false) {
			const htmlContent = DOMPurify.sanitize(
				marked
					.parse(text, {
						breaks: true,
						gfm: true
					})
					.trim()
			);
			const tempDiv = document.createElement('div');
			tempDiv.innerHTML = htmlContent;
			const fragment = DOMParser.fromSchema(state.schema).parse(tempDiv);
			const nodesToInsert = [];

			fragment.content.forEach((node) => {
				if (node.type.name === 'paragraph') {
					nodesToInsert.push(...node.content.content);
				} else {
					nodesToInsert.push(node);
				}
			});

			tr = tr.replaceWith(range.from, range.to, nodesToInsert);
			const newPos = range.from + nodesToInsert.reduce((sum, node) => sum + node.nodeSize, 0);
			tr = tr.setSelection(Selection.near(tr.doc.resolve(newPos)));
		} else if (text.includes('\n')) {
			const nodes = text
				.split('\n')
				.map((line, index) =>
					index === 0
						? state.schema.text(line ? line : [])
						: state.schema.nodes.paragraph.create({}, line ? state.schema.text(line) : undefined)
				);
			tr = tr.replaceWith(range.from, range.to, nodes);
			const newPos = nodes.reduce((pos, node) => pos + node.nodeSize, range.from);
			tr = tr.setSelection(TextSelection.near(tr.doc.resolve(newPos)));
		} else {
			tr = tr.replaceWith(range.from, range.to, text !== '' ? state.schema.text(text) : []);
			tr = tr.setSelection(
				state.selection.constructor.near(tr.doc.resolve(range.from + text.length + 1))
			);
		}

		view.dispatch(tr);

		await tick();
		await inputVariableHandler(text);
		await tick();
		focus({ preventScroll: true });
	};

	let command = '';
	export let showCommands = false;
	$: showCommands =
		command?.charAt(0) === '@' ||
		(command?.charAt(0) === '/' && isFeatureEnabled('prompts')) ||
		(command?.charAt(0) === '#' && isFeatureEnabled('knowledge')) ||
		(command?.charAt(0) === '$' && isFeatureEnabled('skills')) ||
		('\\#' === command?.slice(0, 2) && isFeatureEnabled('knowledge'));
	let suggestions = null;

	let showTools = false;
	let showSkills = false;

	let loaded = false;
	let recording = false;

	let isComposing = false;
	// Safari has a bug where compositionend is not triggered correctly #16615
	// when using the virtual keyboard on iOS.
	let compositionEndedAt = -2e8;
	const isSafari = /^((?!chrome|android).)*safari/i.test(navigator.userAgent);
	function inOrNearComposition(event: Event) {
		if (isComposing) {
			return true;
		}
		// See https://www.stum.de/2016/06/24/handling-ime-events-in-javascript/.
		// On Japanese input method editors (IMEs), the Enter key is used to confirm character
		// selection. On Safari, when Enter is pressed, compositionend and keydown events are
		// emitted. The keydown event triggers newline insertion, which we don't want.
		// This method returns true if the keydown event should be ignored.
		// We only ignore it once, as pressing Enter a second time *should* insert a newline.
		// Furthermore, the keydown event timestamp must be close to the compositionEndedAt timestamp.
		// This guards against the case where compositionend is triggered without the keyboard
		// (e.g. character confirmation may be done with the mouse), and keydown is triggered
		// afterwards- we wouldn't want to ignore the keydown event in this case.
		if (isSafari && Math.abs(event.timeStamp - compositionEndedAt) < 500) {
			compositionEndedAt = -2e8;
			return true;
		}
		return false;
	}

	let chatInputElement;
	let modelSelector;

	let filesInputElement;

	let inputFiles;

	let showInputModal = false;

	export let dragged = false;
	export let dropzoneId = 'chat-pane';
	let shiftKey = false;

	export let placeholder = '';

	type ModelCapability =
		| 'vision'
		| 'file_upload'
		| 'web_search'
		| 'image_generation'
		| 'code_interpreter'
		| 'terminal';
	type ModelCapabilitiesById = Record<string, Partial<Record<ModelCapability, boolean>>>;

	let modelCapabilitiesById: ModelCapabilitiesById = {};
	$: modelCapabilitiesById = Object.fromEntries(
		($models ?? []).map((model) => [model.id, model.info?.meta?.capabilities ?? {}])
	);

	const getCapableModelIds = (
		modelIds: string[],
		capability: ModelCapability,
		capabilitiesById: ModelCapabilitiesById
	) => modelIds.filter((id) => capabilitiesById[id]?.[capability] ?? true);

	let visionCapableModels = [];
	$: visionCapableModels = getCapableModelIds(selectedModelIds, 'vision', modelCapabilitiesById);

	let fileUploadCapableModels = [];
	$: fileUploadCapableModels = getCapableModelIds(
		selectedModelIds,
		'file_upload',
		modelCapabilitiesById
	);

	let webSearchCapableModels = [];
	$: webSearchCapableModels = getCapableModelIds(
		selectedModelIds,
		'web_search',
		modelCapabilitiesById
	);

	let imageGenerationCapableModels = [];
	$: imageGenerationCapableModels = getCapableModelIds(
		selectedModelIds,
		'image_generation',
		modelCapabilitiesById
	);

	let codeInterpreterCapableModels = [];
	$: codeInterpreterCapableModels = getCapableModelIds(
		selectedModelIds,
		'code_interpreter',
		modelCapabilitiesById
	);

	let documentWriterCapableModels = [];
	$: documentWriterCapableModels = (
		atSelectedModel?.id ? [atSelectedModel.id] : selectedModels
	).filter(
		(model) =>
			$models.find((m) => m.id === model)?.info?.meta?.capabilities?.document_writer ?? true
	);

	$: workspaceCapableModels = selectedModelIds.filter(
		(id) => $models.find((m) => m.id === id)?.info?.meta?.capabilities?.workspace === true
	);

	let terminalCapableModels = [];
	$: terminalCapableModels = getCapableModelIds(
		selectedModelIds,
		'terminal',
		modelCapabilitiesById
	);
	$: hasDirectToolServerAccess = $_user?.permissions?.features?.direct_tool_servers ?? true;
	$: showTerminalSelector =
		terminalCapableModels.length > 0 &&
		(($terminalServers ?? []).some((t) => t.id) ||
			(hasDirectToolServerAccess &&
				(($terminalServers ?? []).some((t) => !t.id) ||
					($settings?.terminalServers ?? []).some((s) => s.url))));

	let toggleFilters = [];
	$: toggleFilters = (atSelectedModel?.id ? [atSelectedModel.id] : selectedModels)
		.map((id) => ($models.find((model) => model.id === id) || {})?.filters ?? [])
		.reduce((acc, filters) => acc.filter((f1) => filters.some((f2) => f2.id === f1.id)));

	let showToolsButton = false;
	$: showToolsButton =
		isFeatureEnabled('tools') && (($tools ?? []).length > 0 || ($toolServers ?? []).length > 0);

	let showSkillsButton = false;
	$: showSkillsButton =
		isFeatureEnabled('skills') && ($skills ?? []).some((skill) => skill.is_active);

	let showWebSearchButton = false;
	$: showWebSearchButton =
		selectedModelIds.length === webSearchCapableModels.length &&
		$config?.features?.enable_web_search &&
		$_user?.permissions?.features?.web_search;

	let showImageGenerationButton = false;
	$: showImageGenerationButton =
		selectedModelIds.length === imageGenerationCapableModels.length &&
		$config?.features?.enable_image_generation &&
		$_user?.permissions?.features?.image_generation;

	let showCodeInterpreterButton = false;
	$: showCodeInterpreterButton =
		!$selectedTerminalId &&
		selectedModelIds.length === codeInterpreterCapableModels.length &&
		$config?.features?.enable_code_interpreter &&
		$_user?.permissions?.features?.code_interpreter;

	let showDocumentWriterButton = false;
	$: showDocumentWriterButton =
		(atSelectedModel?.id ? [atSelectedModel.id] : selectedModels).length ===
			documentWriterCapableModels.length &&
		$config?.features?.enable_document_writer &&
		$_user?.permissions?.features?.document_writer;

	$: showWorkspaceButton =
		selectedModelIds.length > 0 &&
		selectedModelIds.length === workspaceCapableModels.length &&
		$config?.features?.enable_sandbox === true &&
		$_user?.permissions?.features?.sandbox === true;
	$: if (!showWorkspaceButton) workspaceEnabled = false;
	// [Gradient] An assistant with Workspace on keeps it on in every chat with it, reloads and retries included.
	// Other assistants only set the starting state.
	$: assistantNeedsWorkspace = $activeAssistant?.info?.meta?.capabilities?.workspace === true;
	$: if (showWorkspaceButton && !workspaceEnabled && assistantNeedsWorkspace) {
		workspaceEnabled = true;
	}
	// [Gradient] Why Workspace cannot run here, shown when the assistant needs it: without this the
	// switch is simply missing and the chat looks as if Workspace were on. The tenant's switch and this
	// person's permission count as not available; the platform's own decision per turn cannot be shown here.
	$: workspaceBlockedReason = showWorkspaceButton
		? ''
		: $config?.features?.enable_sandbox !== true || $_user?.permissions?.features?.sandbox !== true
			? 'Workspace is not available in this environment.'
			: 'The selected model does not support Workspace. Choose another model.';
	$: workspaceMissing = assistantNeedsWorkspace && !showWorkspaceButton;
	// [Gradient] Turning Workspace off in a chat that already used it asks first: its files stay behind.
	$: workspaceUsed = Object.values(history?.messages ?? {}).some(
		(message: any) =>
			(message?.statusHistory ?? []).some((status: any) => status?.action === 'workspace_task') ||
			(message?.files ?? []).some((file: any) => file?.type === 'workspace')
	);
	// Strict data separation (data-sovereignty): a conversation may use the open internet
	// (web search / webpage URLs) OR internal documents (files / KBs / notes), never both.
	// The first side used locks the conversation; the unavailable side is grayed out with a
	// tooltip. All no-ops unless the feature flag is enabled.
	$: strictDataSeparation = $config?.features?.feature_strict_data_separation ?? false;
	$: dataSeparationMessages =
		strictDataSeparation && history ? createMessagesList(history, history.currentId) : [];
	// Side the conversation is already locked to by prior messages (history only — does NOT
	// depend on webSearchEnabled, so the defensive guard below can't form a reactive cycle).
	$: dataSeparationHistorySide = strictDataSeparation
		? getHistorySide(dataSeparationMessages)
		: null;
	$: dataSeparationSide = strictDataSeparation
		? getActiveSide({
				messages: dataSeparationMessages,
				files,
				webSearchEnabled: webSearchEnabled && showWebSearchButton
			})
		: null;
	$: openInternetBlocked = strictDataSeparation && dataSeparationSide === 'internal';
	$: internalBlocked = strictDataSeparation && dataSeparationSide === 'open_internet';
	$: dataSeparationMessage = $i18n.t(
		'Internal documents and the open internet cannot be used in the same conversation.'
	);
	// [Gradient] Pinned-bar buttons for the blocked side are hidden; the "+" menu still
	// shows them grayed out with the explanatory tooltip.
	$: dataSeparationBlockedItems = new Set(
		strictDataSeparation
			? [
					...(openInternetBlocked ? ['attach_webpage', 'web_search'] : []),
					...(internalBlocked
						? [
								'upload_files',
								'capture',
								'attach_files',
								'attach_notes',
								'attach_meetings',
								'knowledge',
								'reference_chats',
								'google_drive',
								'onedrive'
							]
						: [])
				]
			: []
	);

	// [Gradient] "+" menu items shown as buttons in the composer bar: every pinned item and
	// every item that is on, in menu order (inputItems.ts). The "Attach Files"
	// submenu shares the upload_files restriction key with the menu.
	$: inputBarAllowed = (id: string) =>
		(inputMenuRestrictTo === null ||
			inputMenuRestrictTo.includes(id === 'attach_files' ? 'upload_files' : id) ||
			(id.startsWith('filter:') && inputMenuRestrictTo.includes('filters'))) &&
		!dataSeparationBlockedItems.has(id) &&
		(id !== 'external_connections' || externalConnections.length > 0);
	// [Gradient] A live family is on only with a grant; without one its pinned button connects.
	$: liveMailGranted = liveGranted($liveGrants, 'mail') === true;
	$: liveDocumentsGranted = liveGranted($liveGrants, 'live_documents') === true;
	$: liveMailOn = liveMailGranted && liveMailState !== 'off';
	$: liveDocumentsOn = liveDocumentsGranted && liveDocumentsState !== 'off';
	$: inputItemStates = {
		external_connections: itemState(selectedToolSourceIds.length),
		live_mail: itemState(liveMailOn),
		live_documents: itemState(liveDocumentsOn),
		web_search: itemState(webSearchEnabled),
		image_generation: itemState(imageGenerationEnabled),
		code_interpreter: itemState(codeInterpreterEnabled),
		document_writer: itemState(documentWriterEnabled),
		workspace: itemState(workspaceEnabled || workspaceMissing),
		tools: itemState((selectedToolIds ?? []).length),
		skills: itemState((selectedSkillIds ?? []).length),
		...Object.fromEntries(
			(selectedFilterIds ?? []).map((id: string) => [`filter:${id}`, itemState(true)])
		)
	};
	// Items used in this chat keep their button until the next chat, which shows only the
	// ones still on (they carry over through composerTools).
	let usedInputItems: readonly string[] = [];
	let usedInputItemsSession = composerSession;
	$: {
		if (usedInputItemsSession !== composerSession) {
			usedInputItemsSession = composerSession;
			usedInputItems = [];
		}
		usedInputItems = usedItemIds(usedInputItems, inputItemStates);
	}
	$: inputBarItems = barItemIds({
		order: inputItemOrder(toggleFilters.map((filter: { id: string }) => filter.id)),
		pinned: normalizePins($settings?.pinnedInputItems),
		states: inputItemStates,
		used: usedInputItems,
		allowed: inputBarAllowed
	});
	$: inputMenuFileUploadCapableModels = getFilesystemUploadTerminal(
		$selectedTerminalId,
		$terminalServers,
		$settings
	)
		? selectedModelIds
		: fileUploadCapableModels;
	$: inputMenuFileUploadEnabled =
		inputMenuFileUploadCapableModels.length === selectedModelIds.length &&
		$_user?.permissions?.chat?.file_upload;
	$: webUploadEnabled = $_user?.permissions?.chat?.web_upload ?? true;

	$: documentWriterTooltip = pinnedStateTooltip(
		$i18n.t('Document writer'),
		documentWriterEnabled,
		$i18n.t(
			documentWriterEnabled ? 'The model decides whether to write a document' : TOOL_OFF_DESCRIPTION
		)
	);
	$: webSearchTooltip = pinnedStateTooltip(
		$i18n.t('Web Search'),
		webSearchEnabled,
		$i18n.t(webSearchEnabled ? 'The model decides whether to search the web' : TOOL_OFF_DESCRIPTION)
	);

	let inputMenuRef:
		| {
				openTab: (tab: string) => void;
				openWebpageModal: () => void;
				toggleWebSearch: () => void;
				toggleLiveDocuments: () => Promise<void>;
				toggleLiveMail: () => Promise<void>;
				toggleFeature: (
					tool: 'image_generation' | 'code_interpreter' | 'document_writer' | 'workspace'
				) => void;
		  }
		| undefined;
	const pinnedStateTooltip = (label: string, on: boolean, description: string) =>
		`${label}: ${$i18n.t(toolStateLabel(on))}. ${description}`;
	const pinnedLiveTooltip = (label: string, granted: boolean, on: boolean, description: string) =>
		granted
			? pinnedStateTooltip(label, on, on ? description : $i18n.t(TOOL_OFF_DESCRIPTION))
			: `${label}: ${$i18n.t('Not connected')}. ${$i18n.t('Connect your account to use this')}`;
	const pinnedButtonClass =
		'p-[0.375rem] rounded-full bg-transparent text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-800 transition-colors duration-300 focus:outline-hidden shrink-0';
	// An item that is on gets the accent, one that is off none.
	const pinnedToggleClass = (on: boolean) =>
		`p-[0.375rem] flex gap-1.5 items-center text-sm rounded-full border transition-colors duration-300 focus:outline-hidden max-w-full overflow-hidden shrink-0 ${
			on
				? 'text-sky-500 dark:text-sky-300 bg-sky-50 hover:bg-sky-100 dark:bg-sky-400/10 dark:hover:bg-sky-600/10 border-sky-200/40 dark:border-sky-500/20'
				: 'border-transparent bg-transparent text-gray-600 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800'
		}`;

	const googleDriveHandler = async () => {
		let tempItemId: string | null = null;
		try {
			const fileData = await createPicker({
				onFileSelected: ({ name }) => {
					tempItemId = uuidv4();
					files = [
						...files,
						{
							type: 'file',
							file: '',
							id: null,
							url: '',
							name,
							collection_name: '',
							status: 'uploading',
							size: 0,
							error: '',
							itemId: tempItemId
						}
					];
				}
			});
			if (fileData) {
				const file = new File([fileData.blob], fileData.name, {
					type: fileData.blob.type
				});
				await uploadFileHandler(file, true, {}, tempItemId);
			} else if (tempItemId) {
				files = files.filter((f) => f.itemId !== tempItemId);
			}
		} catch (error) {
			if (tempItemId) {
				files = files.filter((f) => f.itemId !== tempItemId);
			}
			console.error('Google Drive Error:', error);
			toast.error(
				$i18n.t('Error accessing Google Drive: {{error}}', {
					error: error.message
				})
			);
		}
	};

	const oneDriveHandler = async () => {
		try {
			const rows = liveConnections(localStorage.token);
			if (!rows) throw new Error('Connection status is loading. Try again.');
			if (
				!rows.some((row) => row.connection.lifecycle === 'enabled' && !row.connection.last_error)
			) {
				await connectLiveSource(localStorage.token);
				toast.info($i18n.t('OneDrive connected. Choose your files again.'));
				return;
			}
			const { references, account } = await beginBusinessDocumentPicker();
			if (!references.length) return;
			const row = matchingPickerConnection(rows, account);
			const grantId =
				row.grantId ?? (await enableLiveFamily(localStorage.token, row.connection.id)).id;
			for (const reference of references) {
				const itemId = uuidv4();
				files = [
					...files,
					{
						type: 'file',
						id: null,
						itemId,
						name: reference.name,
						status: 'uploading',
						size: reference.size
					}
				];
				try {
					const attached = await attachPickedDocument(
						localStorage.token,
						grantId,
						reference,
						itemId
					);
					files = files.map((file) =>
						file.itemId === itemId ? { ...attached, itemId, size: reference.size } : file
					);
				} catch (error) {
					files = files.filter((file) => file.itemId !== itemId);
					toast.error($i18n.t(attachErrorMessage(error)));
				}
			}
		} catch (error) {
			toast.error(
				$i18n.t(
					relinkPrompt(error) ??
						(error instanceof Error ? error.message : 'Could not attach OneDrive file')
				)
			);
		}
	};

	const scrollToBottom = () => {
		const element = document.getElementById('messages-container');
		element.scrollTo({
			top: element.scrollHeight,
			behavior: 'smooth'
		});
	};

	const screenCaptureHandler = async () => {
		try {
			// Request screen media
			const mediaStream = await navigator.mediaDevices.getDisplayMedia({
				video: { cursor: 'never' },
				audio: false
			});
			// Once the user selects a screen, temporarily create a video element
			const video = document.createElement('video');
			video.srcObject = mediaStream;
			// Ensure the video loads without affecting user experience or tab switching
			await video.play();
			// Set up the canvas to match the video dimensions
			const canvas = document.createElement('canvas');
			canvas.width = video.videoWidth;
			canvas.height = video.videoHeight;
			// Grab a single frame from the video stream using the canvas
			const context = canvas.getContext('2d');
			context.drawImage(video, 0, 0, canvas.width, canvas.height);
			// Stop all video tracks (stop screen sharing) after capturing the image
			mediaStream.getTracks().forEach((track) => track.stop());

			// bring back focus to this current tab, so that the user can see the screen capture
			window.focus();

			// Convert the canvas to a Base64 image URL
			const imageUrl = canvas.toDataURL('image/png');
			const blob = await (await fetch(imageUrl)).blob();
			const file = new File([blob], `screen-capture-${Date.now()}.png`, { type: 'image/png' });
			inputFilesHandler([file]);
			// Clean memory: Clear video srcObject
			video.srcObject = null;
		} catch (error) {
			// Handle any errors (e.g., user cancels screen sharing)
			console.error('Error capturing screen:', error);
		}
	};

	const getFilesystemUploadTerminal = (
		selectedId = $selectedTerminalId,
		servers: UploadTerminal[] | null = $terminalServers,
		settingsValue = $settings as typeof $settings & { terminalServers?: UploadTerminal[] }
	) => {
		if (!selectedId) return null;

		const systemTerminal = (servers ?? []).find(
			(t) => t.id && t.id === selectedId && t.config?.chat_uploads === 'filesystem'
		);
		if (systemTerminal) return systemTerminal;

		return (
			(settingsValue?.terminalServers ?? []).find(
				(t) => t.url === selectedId && t.enabled && t.config?.chat_uploads === 'filesystem'
			) ?? null
		);
	};

	const uploadFileHandler = async (file, process = true, itemData = {}, existingItemId = null) => {
		if (!($_user?.permissions?.chat?.file_upload ?? true)) {
			toast.error($i18n.t('You do not have permission to upload files.'));
			if (existingItemId) {
				files = files.filter((item) => item?.itemId !== existingItemId);
			}
			return null;
		}

		const filesystemUploadTerminal = getFilesystemUploadTerminal();

		if (!filesystemUploadTerminal && fileUploadCapableModels.length !== selectedModelIds.length) {
			toast.error($i18n.t('Model(s) do not support file upload'));
			if (existingItemId) {
				files = files.filter((item) => item?.itemId !== existingItemId);
			}
			return null;
		}

		let tempItemId;
		let fileItem: ChatAttachment | undefined;

		if (existingItemId) {
			// Reuse existing placeholder (created by cloud file picker)
			const idx = files.findIndex((f) => f.itemId === existingItemId);
			if (idx !== -1) {
				tempItemId = existingItemId;
				fileItem = files[idx];
				fileItem.size = file.size;
				files = files; // trigger reactivity
			}
		}

		if (!fileItem) {
			// Create new placeholder (original behavior)
			tempItemId = uuidv4();
			fileItem = {
				type: 'file',
				file: '',
				id: null,
				url: '',
				name: file.name,
				collection_name: '',
				status: 'uploading',
				size: file.size,
				error: '',
				itemId: tempItemId,
				...itemData
			};

			if (fileItem.size == 0) {
				toast.error($i18n.t('You cannot upload an empty file.'));
				return null;
			}

			files = [...files, fileItem];
		}

		if (filesystemUploadTerminal?.url) {
			try {
				const cwd =
					(
						await getCwd(
							filesystemUploadTerminal.url,
							filesystemUploadTerminal.key ?? '',
							chatId || undefined
						)
					)?.cwd || '/';
				const uploadedFile = await uploadToTerminal(
					filesystemUploadTerminal.url,
					filesystemUploadTerminal.key ?? '',
					cwd,
					file,
					chatId || undefined
				);

				if (uploadedFile) {
					fileItem.type = 'filesystem';
					fileItem.status = 'uploaded';
					fileItem.id = uploadedFile.path;
					fileItem.path = uploadedFile.path;
					fileItem.url = uploadedFile.path;
					fileItem.size = uploadedFile.size ?? file.size;
					fileItem.file = uploadedFile;
					files = files;
					showFileNavDir.set(uploadedFile.path);
				} else {
					fileItem.status = 'error';
					fileItem.error = $i18n.t('Failed to upload file.');
					toast.error(fileItem.error ?? $i18n.t('Failed to upload file.'));
					files = files.filter((item) => item?.itemId !== tempItemId);
				}
			} catch (e) {
				fileItem.status = 'error';
				fileItem.error = `${e}`;
				toast.error(`${e}`);
				files = files.filter((item) => item?.itemId !== tempItemId);
			} finally {
				onUpdate({ file: fileItem });
			}
			return;
		}

		// [Gradient] Temporary chat normally skips the upload and extracts the file
		// text client-side into a `type: 'text'` item. That item has no server-side
		// file record, and the agent resolves attachments purely by file id
		// (`file-<uuid>` collection / OWUI file content endpoint) — so on
		// agent-routed deployments the attachment is silently dropped and the model
		// is told nothing was attached (GRA-184). Upload it like any other chat so
		// the agent can actually retrieve it. Upstream behaviour is preserved when
		// no agent API is configured.
		const skipUpload = $temporaryChatEnabled && !$config?.features?.feature_agent_api_enabled;

		if (!skipUpload) {
			try {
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

				// During the file upload, file content is automatically extracted.
				const uploadedFile = await uploadFile(localStorage.token, file, metadata, process);

				if (uploadedFile) {
					console.log('File upload completed:', {
						id: uploadedFile.id,
						name: fileItem.name,
						collection: uploadedFile?.meta?.collection_name
					});

					if (uploadedFile.error) {
						console.warn('File upload warning:', uploadedFile.error);
						toast.warning(uploadedFile.error);
					}

					fileItem.file = uploadedFile;
					fileItem.id = uploadedFile.id;
					fileItem.collection_name =
						uploadedFile?.meta?.collection_name || uploadedFile?.collection_name;
					fileItem.content_type = uploadedFile.meta?.content_type || uploadedFile.content_type;
					fileItem.url = `${uploadedFile.id}`;

					// Keep status as 'uploading' if process=true — the file:status
					// Socket.IO event will transition it to 'uploaded' once backend
					// processing (parsing, embedding) completes.
					if (!process) {
						fileItem.status = 'uploaded';
					}

					files = files;
				} else {
					fileItem.status = 'error';
					fileItem.error = $i18n.t('Failed to upload file.');
					files = files.filter((item) => item?.itemId !== tempItemId);
				}
			} catch (e) {
				fileItem.status = 'error';
				fileItem.error = `${e}`;
				toast.error(`${e}`);
				files = files.filter((item) => item?.itemId !== tempItemId);
			} finally {
				onUpdate({ file: fileItem });
			}
		} else {
			// If temporary chat is enabled, we just add the file to the list without uploading it.

			const content = await extractContentFromFile(file).catch((error) => {
				toast.error(
					$i18n.t('Failed to extract content from the file: {{error}}', { error: error })
				);
				return null;
			});

			if (typeof content !== 'string') {
				fileItem.status = 'error';
				fileItem.error = $i18n.t('Failed to extract content from the file.');
				toast.error($i18n.t('Failed to extract content from the file.'));
				files = files.filter((item) => item?.itemId !== tempItemId);
				onUpdate({ file: fileItem });
				return null;
			} else {
				// [Gradient] GRA-219: extracted document content must never enter logs.

				fileItem.status = 'uploaded';
				fileItem.type = 'text';
				fileItem.content = content;
				fileItem.id = uuidv4(); // Temporary ID for the file

				files = files;
				onUpdate({ file: fileItem });
			}
		}
	};

	const inputFilesHandler = async (inputFiles) => {
		console.log('Input files handler called with:', inputFiles);

		if (
			($config?.file?.max_count ?? null) !== null &&
			files.length + inputFiles.length > $config?.file?.max_count
		) {
			toast.error(
				$i18n.t(`You can only chat with a maximum of {{maxCount}} file(s) at a time.`, {
					maxCount: $config?.file?.max_count
				})
			);
			return;
		}

		inputFiles.forEach(async (file) => {
			console.log('Processing file:', {
				name: file.name,
				type: file.type,
				size: file.size,
				extension: file.name.split('.').at(-1)
			});

			if (
				($config?.file?.max_size ?? null) !== null &&
				file.size > ($config?.file?.max_size ?? 0) * 1024 * 1024
			) {
				console.log('File exceeds max size limit:', {
					fileSize: file.size,
					maxSize: ($config?.file?.max_size ?? 0) * 1024 * 1024
				});
				toast.error(
					$i18n.t(`File size should not exceed {{maxSize}} MB.`, {
						maxSize: $config?.file?.max_size
					})
				);
				return;
			}

			if (file['type'].startsWith('image/')) {
				if (visionCapableModels.length === 0) {
					toast.error($i18n.t('Selected model(s) do not support image inputs'));
					return;
				}

				const compressImageHandler = async (imageUrl, settings = {}, config = {}) => {
					// Quick shortcut so we don’t do unnecessary work.
					const settingsCompression = settings?.imageCompression ?? false;
					const configWidth = config?.file?.image_compression?.width ?? null;
					const configHeight = config?.file?.image_compression?.height ?? null;

					// If neither settings nor config wants compression, return original URL.
					if (!settingsCompression && !configWidth && !configHeight) {
						return imageUrl;
					}

					// Default to null (no compression unless set)
					let width = null;
					let height = null;

					// If user/settings want compression, pick their preferred size.
					if (settingsCompression) {
						width = settings?.imageCompressionSize?.width ?? null;
						height = settings?.imageCompressionSize?.height ?? null;
					}

					// Apply config limits as an upper bound if any
					if (configWidth && (width === null || width > configWidth)) {
						width = configWidth;
					}
					if (configHeight && (height === null || height > configHeight)) {
						height = configHeight;
					}

					// Do the compression if required
					if (width || height) {
						return await compressImage(imageUrl, width, height);
					}
					return imageUrl;
				};

				let reader = new FileReader();

				reader.onload = async (event) => {
					if (typeof event.target?.result !== 'string') return;
					let imageUrl = event.target.result;

					// Compress the image if settings or config require it
					imageUrl = await compressImageHandler(imageUrl, $settings, $config);

					if ($temporaryChatEnabled) {
						files = [
							...files,
							{
								type: 'image',
								url: imageUrl
							}
						];
					} else {
						const blob = await (await fetch(imageUrl)).blob();
						const compressedFile = new File([blob], file.name, { type: file.type });

						uploadFileHandler(compressedFile, false);
					}
				};

				reader.readAsDataURL(file['type'] === 'image/heic' ? await convertHeicToJpeg(file) : file);
			} else {
				uploadFileHandler(file);
			}
		});
	};

	const onDragOver = (e: DragEvent) => {
		e.preventDefault();

		// Check if a file or a sidebar chat/folder item is being dragged.
		// Use a custom MIME type to distinguish intentional drags from SortableJS reorder drags
		// (e.g. Notes, Workspace, pinned Models), which also set 'text/plain'.
		if (
			e.dataTransfer?.types?.includes('Files') ||
			e.dataTransfer?.types?.includes('application/x-open-webui-drag')
		) {
			dragged = true;
		} else {
			dragged = false;
		}
	};

	const onDragLeave = (e: DragEvent) => {
		if ((e.currentTarget as HTMLElement)?.contains(e.relatedTarget as Node)) {
			return;
		}
		dragged = false;
	};

	const onDrop = async (e: DragEvent) => {
		e.preventDefault();
		console.log(e);

		// Check if the dropped data is a sidebar chat, folder, note, or model item
		const textData = e.dataTransfer?.getData('text/plain');
		if (textData) {
			try {
				const data = JSON.parse(textData);
				if (data.type === 'chat' && data.id) {
					// Fetch the chat to get its title, then add as a reference chat
					const chat = await getChatById(localStorage.token, data.id);
					if (chat) {
						const chatItem = {
							type: 'chat',
							id: chat.id,
							name: chat.title,
							collection_name: '',
							status: 'processed'
						};
						if (!files.find((f) => f.id === chatItem.id)) {
							files = [...files, chatItem];
						}
					}
					dragged = false;
					e.stopPropagation();
					return;
				} else if (data.type === 'folder' && data.id) {
					// Fetch the folder to get its name, then add as a reference folder
					const folder = await getFolderById(localStorage.token, data.id);
					if (folder) {
						const folderItem = {
							type: 'folder',
							id: folder.id,
							name: folder.name,
							status: 'processed'
						};
						if (!files.find((f) => f.id === folderItem.id)) {
							files = [...files, folderItem];
						}
					}
					dragged = false;
					e.stopPropagation();
					return;
				} else if (data.type === 'note' && data.id) {
					// Fetch the note to get its title, then add as a reference note
					const note = await getNoteById(localStorage.token, data.id);
					if (note) {
						const noteItem = {
							type: 'note',
							id: note.id,
							name: note.title,
							status: 'processed'
						};
						if (!files.find((f) => f.id === noteItem.id)) {
							files = [...files, noteItem];
						}
					}
					dragged = false;
					e.stopPropagation();
					return;
				} else if (data.type === 'model' && data.id) {
					// [Gradient] Drops can bind assistants; only the picker selects an LLM.
					const model = $models.find((m) => m.id === data.id);
					// [Gradient] Assistant drops only bind empty chats.
					if (isAssistant(model)) {
						if (!history?.currentId) activateAssistant(data.id);
					}
					dragged = false;
					e.stopPropagation();
					return;
				}
			} catch {
				// Not valid JSON — fall through to file handling
			}
		}

		if (e.dataTransfer?.files) {
			const inputFiles = Array.from(e.dataTransfer?.files);
			if (inputFiles && inputFiles.length > 0) {
				console.log(inputFiles);
				inputFilesHandler(inputFiles);
			}
		}

		dragged = false;
	};

	const onKeyDown = (e: KeyboardEvent) => {
		if (e.key === 'Shift') {
			shiftKey = true;
		}

		if (
			$settings?.keyboardShortcuts !== false &&
			matchKeybinding(e) === Shortcut.TOGGLE_DICTATION
		) {
			e.preventDefault();
			if (recording) {
				// Confirm and stop recording
				document.getElementById('confirm-recording-button')?.click();
			} else {
				// Start recording (same logic as voice-input-button click)
				document.getElementById('voice-input-button')?.click();
			}
			return;
		}

		if (e.key === 'Escape') {
			console.log('Escape');
			dragged = false;
		}
	};

	const onKeyUp = (e: KeyboardEvent) => {
		if (e.key === 'Shift') {
			shiftKey = false;
		}
	};

	const onFocus = () => {};

	// [Gradient] All activation surfaces apply the same optional starting model.
	const activateAssistant = (query: string) => {
		const defaultId = selectAssistant(
			query,
			!history?.currentId && Object.keys(history?.messages ?? {}).length === 0,
			$i18n,
			urlChoosesLLM($page.url.searchParams, $models)
		);
		if (defaultId) selectedModels = [defaultId];
	};

	const onBlur = () => {
		shiftKey = false;
	};

	onMount(() => {
		if ($config?.features?.enable_live_mail)
			void prefetchLiveConnections(localStorage.token, 'outlook_mail', 'mail').catch(() => {});
		if ($config?.features?.enable_onedrive_business) {
			void prefetchLiveConnections(localStorage.token).catch(() => {});
			void prepareBusinessDocumentPicker().catch(() => {});
		}
		if ($config?.features?.enable_google_drive_integration)
			void initializeGooglePicker().catch(() => {});
		suggestions = [
			{
				char: '@',
				render: getSuggestionRenderer(CommandSuggestionList, {
					i18n,
					onSelect: (e) => {
						const { type, data } = e;

						if (type === 'model') {
							// [Gradient] Mentions bind assistants only before the first message.
							activateAssistant(data.id);
						}

						focus({ preventScroll: true });
					},

					insertTextHandler: insertTextAtCursor,
					onUpload: (e) => {
						const { type, data } = e;

						if (type === 'file') {
							if (files.find((f) => f.id === data.id)) {
								return;
							}
							files = [
								...files,
								{
									...data,
									status: 'processed'
								}
							];
						} else if (type === 'filesystem') {
							const path = data.path ?? data.url ?? data.id;
							if (
								!path ||
								files.find((f) => f.type === 'filesystem' && (f.path ?? f.url ?? f.id) === path)
							) {
								return;
							}
							files = [
								...files,
								{
									type: 'filesystem',
									id: path,
									path,
									url: path,
									name: data.name,
									size: data.size,
									status: 'processed'
								}
							];
						} else {
							if (files.find((f) => f.url === data || f.name === data)) {
								return;
							}
							onUpload(e);
						}
					}
				})
			},
			{
				char: '/',
				command: ({ editor, range, props }) => {
					if (props?.type === 'prompt') {
						void replaceSlashRangeWithPrompt(editor, range, props.content ?? '');
						return;
					}

					if (
						['compact', 'fork', 'status', 'assistant', 'settings', 'temporary'].includes(props?.id)
					) {
						editor.chain().focus().deleteRange(range).run();
						return;
					}

					editor
						.chain()
						.focus()
						.insertContentAt(range, [
							{
								type: 'mention',
								attrs: props
							},
							{ type: 'text', text: ' ' }
						])
						.run();
				},
				render: getSuggestionRenderer(CommandSuggestionList, {
					i18n,
					canCompact: () => !!history?.currentId && contextCompactionEnabled,
					compactDisabled: () => isActive,
					canStatus: () => !!history?.currentId,
					canFork: () => !!history?.currentId && ($_user?.permissions?.chat?.import ?? true),
					forkDisabled: () => isActive,
					canTemporary: () => canToggleTemporary,
					temporaryEnabled: () => $temporaryChatEnabled === true,
					contextUsage: () => statusContextUsage,
					onCompact: compactHandler,
					onStatus: statusHandler,
					onFork: forkHandler,
					// [Gradient] Choosing /assistant opens the assistant mention list.
					onAssistant: () => insertTextAtCursor('@'),
					onSettings: () => showSettings.set(true),
					onTemporary: temporaryHandler,
					onSelect: (e) => {
						const { type, data } = e;

						if (type === 'model') {
							// [Gradient] Mentions bind assistants only before the first message.
							activateAssistant(data.id);
						}

						focus({ preventScroll: true });
					},

					insertTextHandler: insertTextAtCursor,
					onUpload: (e) => {
						const { type, data } = e;

						if (type === 'file') {
							if (files.find((f) => f.id === data.id)) {
								return;
							}
							files = [
								...files,
								{
									...data,
									status: 'processed'
								}
							];
						} else {
							if (files.find((f) => f.url === data || f.name === data)) {
								return;
							}
							onUpload(e);
						}
					}
				})
			},
			{
				char: '#',
				render: getSuggestionRenderer(CommandSuggestionList, {
					i18n,
					onSelect: (e) => {
						const { type, data } = e;

						if (type === 'model') {
							// [Gradient] Mentions bind assistants only before the first message.
							activateAssistant(data.id);
						}

						focus({ preventScroll: true });
					},

					insertTextHandler: insertTextAtCursor,
					onUpload: (e) => {
						const { type, data } = e;

						if (type === 'file') {
							if (files.find((f) => f.id === data.id)) {
								return;
							}
							files = [
								...files,
								{
									...data,
									status: 'processed'
								}
							];
						} else {
							if (files.find((f) => f.url === data || f.name === data)) {
								return;
							}
							onUpload(e);
						}
					}
				})
			},
			...(isFeatureEnabled('skills')
				? [
						{
							char: '$',
							render: getSuggestionRenderer(CommandSuggestionList, {
								i18n,
								onSelect: () => {
									focus({ preventScroll: true });
								},

								insertTextHandler: insertTextAtCursor,
								onUpload: () => {}
							})
						}
					]
				: []),
			{
				char: ':',
				allowSpaces: false,
				command: ({ editor, range, props }) => {
					// Convert the Unicode hex codepoint (e.g. "1F44B") to the actual emoji character (👋)
					const codepoint = props.id;
					const emoji = String.fromCodePoint(parseInt(codepoint, 16));
					editor.chain().focus().deleteRange(range).insertContent(emoji).run();
				},
				render: getSuggestionRenderer(CommandSuggestionList, {
					i18n,
					onSelect: () => {
						focus({ preventScroll: true });
					},

					insertTextHandler: insertTextAtCursor,
					onUpload: () => {}
				})
			}
		];
		loaded = true;

		window.setTimeout(() => {
			const chatInput = document.getElementById('chat-input');
			chatInput?.focus();
		}, 0);

		window.addEventListener('keydown', onKeyDown);
		window.addEventListener('keyup', onKeyUp);

		window.addEventListener('focus', onFocus);
		window.addEventListener('blur', onBlur);

		let isDestroyed = false;
		let dropzoneElement: HTMLElement | null = null;
		const initialize = async () => {
			await tick();
			if (isDestroyed) return;

			dropzoneElement = document.getElementById(dropzoneId);
			if (dropzoneElement) {
				dropzoneElement.addEventListener('dragover', onDragOver, true);
				dropzoneElement.addEventListener('drop', onDrop, true);
				dropzoneElement.addEventListener('dragleave', onDragLeave);
			}
		};
		initialize();

		return () => {
			isDestroyed = true;

			window.removeEventListener('keydown', onKeyDown);
			window.removeEventListener('keyup', onKeyUp);

			window.removeEventListener('focus', onFocus);
			window.removeEventListener('blur', onBlur);

			if (dropzoneElement) {
				dropzoneElement.removeEventListener('dragover', onDragOver, true);
				dropzoneElement.removeEventListener('drop', onDrop, true);
				dropzoneElement.removeEventListener('dragleave', onDragLeave);
			}
		};
	});
</script>

<ToolServersModal bind:show={showTools} {selectedToolIds} />
<SkillsModal bind:show={showSkills} {selectedSkillIds} />

<InputVariablesModal
	bind:show={showInputVariablesModal}
	variables={inputVariables}
	onSave={inputVariablesModalCallback}
/>

<ValvesModal
	bind:show={showValvesModal}
	userValves={true}
	type={selectedValvesType}
	id={selectedValvesItemId ?? null}
	on:save={async () => {
		await tick();
	}}
	on:close={() => {
		integrationsMenuCloseOnOutsideClick = true;
	}}
/>

<InputModal
	bind:show={showInputModal}
	bind:value={prompt}
	bind:inputContent
	onChange={(content) => {
		// [Gradient] GRA-219: confirmation content may include document text.
		chatInputElement?.setContent(content?.json ?? null);
	}}
	onClose={async () => {
		await tick();
		focus();
	}}
/>

{#if loaded}
	<div class="w-full">
		<div class=" mx-auto inset-x-0 bg-transparent flex justify-center">
			<div
				class="flex flex-col px-3 {($settings?.widescreenMode ?? null)
					? 'max-w-full'
					: 'max-w-[58rem]'} w-full"
			>
				<div class="relative">
					{#if autoScroll === false && history?.currentId}
						<div
							class=" absolute -top-12 left-0 right-0 flex justify-center z-30 pointer-events-none"
						>
							<button
								aria-label={$i18n.t('Scroll to bottom')}
								class=" bg-white border border-gray-100 dark:border-none dark:bg-white/20 p-1.5 rounded-full pointer-events-auto"
								on:click={() => {
									autoScroll = true;
									scrollToBottom();
								}}
							>
								<svg
									xmlns="http://www.w3.org/2000/svg"
									viewBox="0 0 20 20"
									fill="currentColor"
									class="w-5 h-5"
								>
									<path
										fill-rule="evenodd"
										d="M10 3a.75.75 0 01.75.75v10.638l3.96-4.158a.75.75 0 111.08 1.04l-5.25 5.5a.75.75 0 01-1.08 0l-5.25-5.5a.75.75 0 111.08-1.04l3.96 4.158V3.75A.75.75 0 0110 3z"
										clip-rule="evenodd"
									/>
								</svg>
							</button>
						</div>
					{/if}
				</div>
			</div>
		</div>

		<div class="bg-transparent">
			<div
				class="{($settings?.widescreenMode ?? null)
					? 'max-w-full'
					: 'max-w-[58rem]'} px-2 mx-auto inset-x-0"
			>
				<div class="">
					<!-- [Gradient] -->
					<input
						bind:this={filesInputElement}
						bind:files={inputFiles}
						type="file"
						hidden
						multiple
						on:change={async () => {
							if (inputFiles && inputFiles.length > 0) {
								const _inputFiles = Array.from(inputFiles);
								inputFilesHandler(_inputFiles);
							} else {
								toast.error($i18n.t(`File not found.`));
							}

							filesInputElement.value = '';
						}}
					/>

					<div class={recording ? '' : 'hidden'}>
						<VoiceRecording
							bind:recording
							onCancel={async () => {
								recording = false;

								await tick();
								focus({ preventScroll: true });
							}}
							onConfirm={async (data) => {
								const { text } = data;

								recording = false;

								await tick();
								await insertTextAtCursor(`${text}`);
								await tick();
								focus({ preventScroll: true });

								if ($settings?.speechAutoSend ?? false) {
									dispatch('submit', prompt);
								}
							}}
						/>
					</div>
					<form
						class="w-full flex flex-col gap-1.5 {recording ? 'hidden' : ''}"
						on:submit|preventDefault={() => {
							dispatch('submit', prompt);
						}}
					>
						<button
							id="generate-message-pair-button"
							aria-label={$i18n.t('Generate message pair')}
							class="hidden"
							on:click={() => createMessagePair(prompt)}
						></button>

						{#if askUser?.show}
							<div class="mx-1">
								<AskUserCard
									show={askUser.show}
									questions={askUser.questions}
									allowOther={askUser.allowOther}
									timeoutMs={askUser.timeoutMs}
									on:confirm={(e) => {
										askUser.onConfirm(e.detail);
									}}
									on:cancel={() => {
										askUser.onCancel();
									}}
								/>
							</div>
						{/if}

						<!-- Task list display -->
						{#if isActive && chatTasks.length > 0}
							<div class="mx-1">
								<TaskList tasks={chatTasks} />
							</div>
						{/if}

						<!-- Queued messages display -->
						{#if messageQueue.length > 0}
							<div
								class="mb-1 mx-2 py-0.5 px-1.5 rounded-2xl bg-white dark:bg-gray-900/60 border border-gray-100 dark:border-gray-800/50 overflow-x-hidden overflow-y-auto max-h-[25vh]"
							>
								{#each messageQueue as queuedMessage (queuedMessage.id)}
									<QueuedMessageItem
										id={queuedMessage.id}
										content={queuedMessage.prompt}
										files={queuedMessage.files}
										onSendNow={onQueueSendNow}
										onEdit={onQueueEdit}
										onDelete={onQueueDelete}
									/>
								{/each}
							</div>
						{/if}

						{#if showStatusPanel}
							<div class="mx-1 rounded-2xl bg-white text-xs dark:bg-gray-900">
								<div class="flex items-center justify-between px-3 py-1.5">
									<div class="flex items-center gap-1.5 text-xs text-gray-700 dark:text-gray-300">
										<span>Status</span>
									</div>

									<button
										type="button"
										class="text-xs text-gray-400 transition-colors hover:text-gray-600 dark:hover:text-gray-300"
										on:click={() => {
											showStatusPanel = false;
										}}
									>
										Close
									</button>
								</div>

								<div class="space-y-0.5 px-3 pb-2">
									<div class="rounded-xl py-0.5 text-gray-600 dark:text-gray-400">
										<div class="flex min-h-4 items-center gap-3">
											<span class="min-w-0 flex-1 truncate">Context usage</span>
											<span
												class="shrink-0 font-mono text-[0.625rem] text-gray-400 dark:text-gray-600"
											>
												{contextValue}
											</span>
										</div>
										{#if contextHasThreshold}
											<div
												class="mt-1.5 h-0.5 overflow-hidden rounded-full bg-gray-100 dark:bg-white/8"
											>
												<div
													class="h-full rounded-full bg-gray-300 dark:bg-white/20"
													style={`width: ${contextBarPercent}%`}
												></div>
											</div>
										{/if}
									</div>

									{#if messageQueue.length}
										<div class="flex min-h-5 items-center gap-3 text-gray-600 dark:text-gray-400">
											<span class="min-w-0 flex-1 truncate">Queued messages</span>
											<span class="font-mono text-[0.625rem] text-gray-400 dark:text-gray-600">
												{messageQueue.length}
											</span>
										</div>
									{/if}

									{#if chatTasks.length}
										<div class="flex min-h-5 items-center gap-3 text-gray-600 dark:text-gray-400">
											<span class="min-w-0 flex-1 truncate">Tasks</span>
											<span class="font-mono text-[0.625rem] text-gray-400 dark:text-gray-600">
												{chatTasks.length}
											</span>
										</div>
									{/if}

									<div class="flex min-h-5 items-center gap-3 text-gray-600 dark:text-gray-400">
										<span class="min-w-0 flex-1 truncate">Chat ID</span>
										{#if chatId}
											<button
												type="button"
												class="min-w-0 max-w-[18rem] truncate font-mono text-[0.625rem] text-gray-400 underline-offset-2 transition-colors duration-75 hover:text-gray-700 hover:underline dark:text-gray-600 dark:hover:text-gray-200"
												on:click={copyStatusChatId}
											>
												{copiedStatusChatId ? $i18n.t('Copied') : chatId}
											</button>
										{:else}
											<span class="font-mono text-[0.625rem] text-gray-400 dark:text-gray-600">
												none
											</span>
										{/if}
									</div>
								</div>
							</div>
						{/if}

						<div
							id="message-input-container"
							class="flex-1 flex flex-col relative w-full shadow-lg rounded-3xl border {$temporaryChatEnabled
								? 'border-dashed border-gray-100 dark:border-gray-800 hover:border-gray-200 focus-within:border-gray-200 hover:dark:border-gray-700 focus-within:dark:border-gray-700'
								: ' border-gray-100/30 dark:border-gray-850/30 hover:border-gray-200 focus-within:border-gray-100 hover:dark:border-gray-800 focus-within:dark:border-gray-800'} {($settings?.highContrastMode ??
							false)
								? 'focus-within:outline focus-within:outline-2 focus-within:-outline-offset-2 focus-within:outline-blue-500 [&_.ProseMirror:focus-visible]:outline-none!'
								: ''}  transition px-0.5 bg-white/5 dark:bg-gray-500/5 backdrop-blur-sm dark:text-gray-100"
							dir={$settings?.chatDirection ?? 'auto'}
						>
							{#if atSelectedModel !== undefined}
								<div class="px-2.5 pt-2.5 text-left w-full flex flex-col z-10">
									<div class="flex items-center justify-between w-full">
										<div class="pl-[0.0625rem] flex items-center gap-2 text-sm dark:text-gray-500">
											<img
												alt="model profile"
												class="size-3.5 max-w-[1.75rem] object-cover rounded-full"
												src={`${WEBUI_API_BASE_URL}/models/model/profile/image?id=${$models.find((model) => model.id === atSelectedModel.id).id}&lang=${$i18n.language}`}
											/>
											<div class="translate-y-[0.5px]">
												<span class="">{atSelectedModel.name}</span>
											</div>
										</div>
										<div>
											<button
												class="flex items-center dark:text-gray-500"
												on:click={() => {
													atSelectedModel = undefined;
												}}
											>
												<XMark />
											</button>
										</div>
									</div>
								</div>
							{/if}

							{#if files.length > 0}
								<div
									class="mx-2 mt-2 pb-1 flex items-center flex-wrap gap-1.5"
									dir={$settings?.chatDirection ?? 'auto'}
								>
									{#each files as file, fileIdx}
										{#if file.type === 'image' || (file?.content_type ?? '').startsWith('image/')}
											{@const fileUrl =
												file.url?.startsWith('data') || file.url?.startsWith('http')
													? file.url
													: `${WEBUI_API_BASE_URL}/files/${file.url}${file?.content_type ? '/content' : ''}`}
											<div class=" relative group">
												<div class="relative flex items-center">
													<Image
														src={fileUrl}
														alt=""
														imageClassName=" size-10 rounded-xl object-cover"
													/>
													{#if selectedModelIds.length !== visionCapableModels.length}
														<Tooltip
															className=" absolute top-1 left-1"
															content={$i18n.t('{{ models }}', {
																models: selectedModelIds
																	.filter((id) => !visionCapableModels.includes(id))
																	.join(', ')
															})}
														>
															<svg
																xmlns="http://www.w3.org/2000/svg"
																viewBox="0 0 24 24"
																fill="currentColor"
																aria-hidden="true"
																class="size-4 fill-yellow-300"
															>
																<path
																	fill-rule="evenodd"
																	d="M9.401 3.003c1.155-2 4.043-2 5.197 0l7.355 12.748c1.154 2-.29 4.5-2.599 4.5H4.645c-2.309 0-3.752-2.5-2.598-4.5L9.4 3.003ZM12 8.25a.75.75 0 0 1 .75.75v3.75a.75.75 0 0 1-1.5 0V9a.75.75 0 0 1 .75-.75Zm0 8.25a.75.75 0 1 0 0-1.5.75.75 0 0 0 0 1.5Z"
																	clip-rule="evenodd"
																/>
															</svg>
														</Tooltip>
													{/if}
												</div>
												<div class=" absolute -top-1 -right-1">
													<button
														class=" bg-white text-black border border-white rounded-full {($settings?.highContrastMode ??
														false)
															? ''
															: 'hover-reveal transition'}"
														type="button"
														aria-label={$i18n.t('Remove file')}
														on:click={() => {
															files.splice(fileIdx, 1);
															files = files;
														}}
													>
														<svg
															xmlns="http://www.w3.org/2000/svg"
															viewBox="0 0 20 20"
															fill="currentColor"
															aria-hidden="true"
															class="size-4"
														>
															<path
																d="M6.28 5.22a.75.75 0 00-1.06 1.06L8.94 10l-3.72 3.72a.75.75 0 101.06 1.06L10 11.06l3.72 3.72a.75.75 0 101.06-1.06L11.06 10l3.72-3.72a.75.75 0 00-1.06-1.06L10 8.94 6.28 5.22z"
															/>
														</svg>
													</button>
												</div>
											</div>
										{:else}
											<FileItem
												item={file}
												name={file.name ?? ''}
												type={file.type}
												size={file?.size ?? 0}
												loading={isPending(file)}
												dismissible={true}
												edit={!agentRouted}
												small={true}
												modal={['file', 'collection'].includes(file?.type)}
												on:dismiss={async () => {
													// Remove from UI state
													files.splice(fileIdx, 1);
													files = files;
												}}
												on:click={() => {
													console.log(file);
												}}
											/>
										{/if}
									{/each}
								</div>
							{/if}

							<div class="px-2 relative">
								{#if prompt.split('\n').length > 2}
									<button
										type="button"
										class="absolute top-2.5 right-3 z-20 p-1 rounded-lg hover:bg-gray-100/50 dark:hover:bg-gray-800/50"
										aria-label="Expand input"
										on:click={() => {
											showInputModal = true;
										}}
									>
										<Expand />
									</button>
								{/if}

								<div
									class="scrollbar-hidden rtl:text-right ltr:text-left bg-transparent dark:text-gray-100 outline-hidden w-full pb-0.5 px-1 resize-none h-fit max-h-96 overflow-auto {files.length ===
									0
										? atSelectedModel !== undefined
											? 'pt-1'
											: 'pt-2'
										: ''}"
									id="chat-input-container"
								>
									{#if suggestions}
										{#key $settings?.richTextInput ?? true}
											{#key $settings?.showFormattingToolbar ?? false}
												<RichTextInput
													bind:this={chatInputElement}
													id="chat-input"
													editable={!showInputModal}
													onChange={(content) => {
														prompt = content.md;
														inputContent = content;
														command = getCommand();
													}}
													json={true}
													richText={$settings?.richTextInput ?? true}
													messageInput={true}
													showFormattingToolbar={$settings?.showFormattingToolbar ?? false}
													floatingMenuPlacement={'top-start'}
													insertPromptAsRichText={$settings?.insertPromptAsRichText ?? false}
													shiftEnter={!($settings?.ctrlEnterToSend ?? false) &&
														!$mobile &&
														!(
															'ontouchstart' in window ||
															navigator.maxTouchPoints > 0 ||
															navigator.msMaxTouchPoints > 0
														)}
													placeholder={placeholder ? placeholder : $i18n.t('Send a Message')}
													largeTextAsFile={($settings?.largeTextAsFile ?? false) && !shiftKey}
													autocomplete={$config?.features?.enable_autocomplete_generation &&
														($settings?.promptAutocomplete ?? false)}
													generateAutoCompletion={async (text) => {
														if (selectedModelIds.length === 0 || !selectedModelIds.at(0)) {
															return null;
														}

														const res = await generateAutoCompletion(
															localStorage.token,
															selectedModelIds.at(0),
															text,
															history?.currentId
																? createMessagesList(history, history.currentId)
																: null
														).catch((error) => {
															console.log(error);

															return null;
														});

														console.log(res);
														return res;
													}}
													{suggestions}
													oncompositionstart={() => (isComposing = true)}
													oncompositionend={(e) => {
														compositionEndedAt = e.timeStamp;
														isComposing = false;
													}}
													on:keydown={async (e) => {
														e = e.detail.event;

														const isCtrlPressed = e.ctrlKey || e.metaKey; // metaKey is for Cmd key on Mac
														const suggestionsContainerElement =
															document.getElementById('suggestions-container');

														if (e.key === 'Escape') {
															stopResponse();
														}

														if (prompt === '' && e.key == 'ArrowUp') {
															e.preventDefault();

															const userMessageElement = [
																...document.getElementsByClassName('user-message')
															]?.at(-1);

															if (userMessageElement) {
																userMessageElement.scrollIntoView({ block: 'center' });
																const editButton = [
																	...document.getElementsByClassName('edit-user-message-button')
																]?.at(-1);

																editButton?.click();
															}
														}

														if (!suggestionsContainerElement) {
															if (
																!$mobile ||
																!(
																	'ontouchstart' in window ||
																	navigator.maxTouchPoints > 0 ||
																	navigator.msMaxTouchPoints > 0
																)
															) {
																if (inOrNearComposition(e)) {
																	return;
																}

																// Uses keyCode '13' for Enter key for chinese/japanese keyboards.
																//
																// Depending on the user's settings, it will send the message
																// either when Enter is pressed or when Ctrl+Enter is pressed.
																const enterPressed =
																	($settings?.ctrlEnterToSend ?? false)
																		? (e.key === 'Enter' || e.keyCode === 13) && isCtrlPressed
																		: (e.key === 'Enter' || e.keyCode === 13) && !e.shiftKey;

																if (enterPressed) {
																	e.preventDefault();
																	if (prompt !== '' || files.length > 0) {
																		dispatch('submit', prompt);
																	}
																}
															}
														}

														if (e.key === 'Escape') {
															console.log('Escape');
															atSelectedModel = undefined;
														}
													}}
													on:paste={async (e) => {
														e = e.detail.event;
														console.log(e);

														const clipboardData = e.clipboardData || window.clipboardData;

														if (clipboardData && clipboardData.items) {
															for (const item of clipboardData.items) {
																if (item.type === 'text/plain') {
																	if (($settings?.largeTextAsFile ?? false) && !shiftKey) {
																		const text = clipboardData.getData('text/plain');

																		if (text.length > PASTED_TEXT_CHARACTER_LIMIT) {
																			e.preventDefault();
																			const blob = new Blob([text], { type: 'text/plain' });
																			const file = new File(
																				[blob],
																				`Pasted_Text_${Date.now()}.txt`,
																				{
																					type: 'text/plain'
																				}
																			);

																			await uploadFileHandler(file, true, { context: 'full' });
																		}
																	}
																} else {
																	const file = item.getAsFile();
																	if (file) {
																		await inputFilesHandler([file]);
																		e.preventDefault();
																	}
																}
															}
														}
													}}
												/>
											{/key}
										{/key}
									{/if}
								</div>
							</div>

							<div class=" flex justify-between mt-0.5 mb-2 mx-0.5 max-w-full" dir="ltr">
								<div class="ml-1 self-end flex items-center flex-1 min-w-0">
									<!-- [Gradient] One "+" menu holds context, knowledge and tools. -->
									{#if isFeatureEnabled('input_menu')}
										<!-- [Gradient] Bind this chat's external connection selection. -->
										<InputMenu
											bind:this={inputMenuRef}
											bind:liveDocumentsState
											bind:liveMailState
											restrictTo={inputMenuRestrictTo}
											{openInternetBlocked}
											{internalBlocked}
											{dataSeparationMessage}
											bind:files
											selectedModels={selectedModelIds}
											fileUploadCapableModels={inputMenuFileUploadCapableModels}
											{toolApprovalMode}
											{onToolApprovalModeChange}
											{screenCaptureHandler}
											{inputFilesHandler}
											uploadFilesHandler={() => {
												filesInputElement.click();
											}}
											uploadGoogleDriveHandler={googleDriveHandler}
											uploadOneDriveHandler={oneDriveHandler}
											{onUpload}
											{toggleFilters}
											{showWebSearchButton}
											{showImageGenerationButton}
											{showCodeInterpreterButton}
											{showDocumentWriterButton}
											{showWorkspaceButton}
											workspaceUsed={workspaceUsed && !assistantNeedsWorkspace}
											workspaceRequired={assistantNeedsWorkspace}
											{workspaceBlockedReason}
											bind:selectedToolIds
											{externalConnections}
											onRefreshExternalConnections={refreshExternalConnections}
											bind:selectedToolSourceIds
											bind:selectedSkillIds
											bind:selectedFilterIds
											bind:webSearchEnabled
											bind:imageGenerationEnabled
											bind:codeInterpreterEnabled
											bind:documentWriterEnabled
											bind:workspaceEnabled
											oauthRedirectHandler={(tool: {
												id: string;
												serverId: string;
												authType?: string | null;
											}) => oauthRedirectHandler(tool, chatInputDraft)}
											{onWebSearchToggle}
											closeOnOutsideClick={integrationsMenuCloseOnOutsideClick}
											onShowValves={(e) => {
												const { type, id } = e;
												selectedValvesType = type;
												selectedValvesItemId = id;
												showValvesModal = true;
												integrationsMenuCloseOnOutsideClick = false;
											}}
											onClose={async () => {
												await tick();

												const chatInput = document.getElementById('chat-input');
												chatInput?.focus();
											}}
										>
											<button
												type="button"
												id="input-menu-button"
												class="bg-transparent hover:bg-gray-100 text-gray-700 dark:text-white dark:hover:bg-gray-800 rounded-full size-[1.875rem] flex justify-center items-center outline-hidden focus:outline-hidden shrink-0"
												aria-label={$i18n.t('More')}
											>
												<PlusAlt className="size-5" />
											</button>
										</InputMenu>
									{/if}

									<div class="flex flex-1 items-center min-w-0 overflow-x-auto scrollbar-none">
										{#if selectedModelIds.length === 1 && $models.find((m) => m.id === selectedModelIds[0])?.has_user_valves}
											<div class="ml-1 flex gap-1.5 shrink-0">
												<Tooltip content={$i18n.t('Valves')} placement="top">
													<button
														type="button"
														id="model-valves-button"
														class="bg-transparent hover:bg-gray-100 text-gray-700 dark:text-white dark:hover:bg-gray-800 rounded-full size-[1.875rem] flex justify-center items-center outline-hidden focus:outline-hidden"
														on:click={() => {
															selectedValvesType = 'function';
															selectedValvesItemId = selectedModelIds[0]?.split('.')[0];
															showValvesModal = true;
														}}
													>
														<Knobs className="size-4" strokeWidth="1.5" />
													</button>
												</Tooltip>
											</div>
										{/if}

										<!-- [Gradient] Scrolls sideways on narrow screens instead of overflowing. -->
										<div
											class="ml-1 flex gap-1.5 min-w-0 overflow-x-auto scrollbar-none"
											use:overflowFade
										>
											<!-- [Gradient] Pinned or active "+" menu items, same gates as the menu. -->
											{#each inputBarItems as itemId (itemId)}
												{#if itemId === 'upload_files' && inputMenuFileUploadEnabled}
													<Tooltip content={$i18n.t('Upload Files')} placement="top">
														<button
															class={pinnedButtonClass}
															type="button"
															aria-label={$i18n.t('Upload Files')}
															on:click={() => filesInputElement.click()}
														>
															<Clip className="size-4" />
														</button>
													</Tooltip>
												{:else if itemId === 'capture' && inputMenuFileUploadEnabled && isFeatureEnabled('capture')}
													<Tooltip content={$i18n.t('Capture')} placement="top">
														<button
															class={pinnedButtonClass}
															type="button"
															aria-label={$i18n.t('Capture')}
															on:click={() => {
																if (!$mobile) {
																	screenCaptureHandler();
																} else {
																	document.getElementById('camera-input')?.click();
																}
															}}
														>
															<Camera className="size-4" />
														</button>
													</Tooltip>
												{:else if itemId === 'attach_webpage' && webUploadEnabled && isFeatureEnabled('webpage_url')}
													<Tooltip content={$i18n.t('Webpage URL')} placement="top">
														<button
															class={pinnedButtonClass}
															type="button"
															aria-label={$i18n.t('Webpage URL')}
															on:click={() => inputMenuRef?.openWebpageModal()}
														>
															<Link className="size-4" />
														</button>
													</Tooltip>
												{:else if itemId === 'attach_files' && inputMenuFileUploadEnabled}
													<Tooltip content={$i18n.t('Attach Files')} placement="top">
														<button
															class={pinnedButtonClass}
															type="button"
															aria-label={$i18n.t('Attach Files')}
															on:click={() => inputMenuRef?.openTab('files')}
														>
															<DocumentArrowUp className="size-4" />
														</button>
													</Tooltip>
												{:else if itemId === 'attach_notes' && ($config?.features?.enable_notes ?? false)}
													<Tooltip content={$i18n.t('Attach Notes')} placement="top">
														<button
															class={pinnedButtonClass}
															type="button"
															aria-label={$i18n.t('Attach Notes')}
															on:click={() => inputMenuRef?.openTab('notes')}
														>
															<PageEdit className="size-4" />
														</button>
													</Tooltip>
												{:else if itemId === 'attach_meetings' && $meetingsAvailable}
													<Tooltip content={$i18n.t('Attach meetings')} placement="top">
														<button
															class={pinnedButtonClass}
															type="button"
															aria-label={$i18n.t('Attach meetings')}
															on:click={() => inputMenuRef?.openTab('meetings')}
														>
															<Mic className="size-4" />
														</button>
													</Tooltip>
												{:else if itemId === 'google_drive' && inputMenuFileUploadEnabled && $config?.features?.enable_google_drive_integration}
													<Tooltip content={$i18n.t('Google Drive')} placement="top">
														<button
															class={pinnedButtonClass}
															type="button"
															aria-label={$i18n.t('Google Drive')}
															on:click={googleDriveHandler}
														>
															<GoogleDrive className="size-4" />
														</button>
													</Tooltip>
												{:else if itemId === 'onedrive' && inputMenuFileUploadEnabled && $config?.features?.enable_onedrive_integration && $config?.features?.enable_onedrive_business}
													<Tooltip content={$i18n.t('OneDrive files')} placement="top">
														<button
															class={pinnedButtonClass}
															type="button"
															aria-label={$i18n.t('OneDrive files')}
															on:click={() => {
																oneDriveHandler();
															}}
														>
															<OneDrive className="size-4" />
														</button>
													</Tooltip>
												{:else if itemId === 'knowledge' && isFeatureEnabled('knowledge')}
													<Tooltip content={$i18n.t('Knowledge database')} placement="top">
														<button
															class={pinnedButtonClass}
															type="button"
															aria-label={$i18n.t('Knowledge database')}
															on:click={() => inputMenuRef?.openTab('knowledge')}
														>
															<FolderOpen className="size-4" />
														</button>
													</Tooltip>
												{:else if itemId === 'reference_chats' && isFeatureEnabled('reference_chats')}
													<Tooltip content={$i18n.t('Reference chats')} placement="top">
														<button
															class={pinnedButtonClass}
															type="button"
															aria-label={$i18n.t('Reference chats')}
															on:click={() => inputMenuRef?.openTab('chats')}
														>
															<ClockRotateRight className="size-4" />
														</button>
													</Tooltip>
												{:else if itemId === 'web_search' && showWebSearchButton}
													<Tooltip
														content={imageGenerationEnabled
															? $i18n.t(
																	'Web search and image generation cannot run in the same turn'
																)
															: webSearchTooltip}
														placement="top"
													>
														<button
															type="button"
															aria-label={webSearchTooltip}
															aria-pressed={webSearchEnabled}
															on:click|preventDefault={() => inputMenuRef?.toggleWebSearch()}
															class={pinnedToggleClass(webSearchEnabled)}
														>
															<GlobeAlt className="size-4" strokeWidth="1.75" />
														</button>
													</Tooltip>
												{:else if itemId === 'image_generation' && showImageGenerationButton}
													<Tooltip
														content={webSearchEnabled
															? $i18n.t(
																	'Web search and image generation cannot run in the same turn'
																)
															: pinnedStateTooltip(
																	$i18n.t('Image'),
																	imageGenerationEnabled,
																	imageGenerationEnabled
																		? $i18n.t('Generate an image')
																		: $i18n.t(TOOL_OFF_DESCRIPTION)
																)}
														placement="top"
													>
														<button
															type="button"
															aria-label={$i18n.t('Image')}
															aria-pressed={imageGenerationEnabled}
															on:click|preventDefault={() =>
																inputMenuRef?.toggleFeature('image_generation')}
															class={pinnedToggleClass(imageGenerationEnabled)}
														>
															<Photo className="size-4" strokeWidth="1.75" />
														</button>
													</Tooltip>
												{:else if itemId === 'live_mail' && $config?.features?.enable_live_mail}
													<Tooltip
														content={pinnedLiveTooltip(
															$i18n.t('Mail search'),
															liveMailGranted,
															liveMailOn,
															$i18n.t('The model decides whether to search your mail')
														)}
														placement="top"
													>
														<button
															type="button"
															aria-label={liveMailGranted
																? `${$i18n.t('Mail search')}: ${$i18n.t(toolStateLabel(liveMailOn))}`
																: pinnedLiveTooltip($i18n.t('Mail search'), false, false, '')}
															aria-pressed={liveMailGranted ? liveMailOn : undefined}
															on:click|preventDefault={() => inputMenuRef?.toggleLiveMail()}
															class={pinnedToggleClass(liveMailOn)}
														>
															<MailSearch className="size-4" />
															{#if !liveMailGranted}
																<span class="text-xs font-medium pr-1">{$i18n.t('Connect')}</span>
															{/if}
														</button>
													</Tooltip>
												{:else if itemId === 'live_documents' && $config?.features?.enable_live_documents}
													<Tooltip
														content={pinnedLiveTooltip(
															$i18n.t('OneDrive search'),
															liveDocumentsGranted,
															liveDocumentsOn,
															$i18n.t('The model decides whether to search OneDrive')
														)}
														placement="top"
													>
														<button
															type="button"
															aria-label={liveDocumentsGranted
																? `${$i18n.t('OneDrive search')}: ${$i18n.t(toolStateLabel(liveDocumentsOn))}`
																: pinnedLiveTooltip($i18n.t('OneDrive search'), false, false, '')}
															aria-pressed={liveDocumentsGranted ? liveDocumentsOn : undefined}
															on:click|preventDefault={() => inputMenuRef?.toggleLiveDocuments()}
															class={pinnedToggleClass(liveDocumentsOn)}
														>
															<OneDriveSearch className="size-4" />
															{#if !liveDocumentsGranted}
																<span class="text-xs font-medium pr-1">{$i18n.t('Connect')}</span>
															{/if}
														</button>
													</Tooltip>
												{:else if itemId === 'code_interpreter' && showCodeInterpreterButton}
													<Tooltip
														content={pinnedStateTooltip(
															$i18n.t('Code Interpreter'),
															codeInterpreterEnabled,
															codeInterpreterEnabled
																? $i18n.t('Execute code for analysis')
																: $i18n.t(TOOL_OFF_DESCRIPTION)
														)}
														placement="top"
													>
														<button
															type="button"
															aria-label={codeInterpreterEnabled
																? $i18n.t('Disable Code Interpreter')
																: $i18n.t('Enable Code Interpreter')}
															aria-pressed={codeInterpreterEnabled}
															on:click|preventDefault={() =>
																inputMenuRef?.toggleFeature('code_interpreter')}
															class={pinnedToggleClass(codeInterpreterEnabled)}
														>
															<Terminal className="size-4" strokeWidth="1.75" />
														</button>
													</Tooltip>
												{:else if itemId === 'document_writer' && showDocumentWriterButton}
													<Tooltip content={documentWriterTooltip} placement="top">
														<button
															type="button"
															aria-label={documentWriterTooltip}
															aria-pressed={documentWriterEnabled}
															on:click|preventDefault={() =>
																inputMenuRef?.toggleFeature('document_writer')}
															class={pinnedToggleClass(documentWriterEnabled)}
														>
															<Document className="size-4" strokeWidth="1.75" />
														</button>
													</Tooltip>
												{:else if itemId === 'external_connections' && externalConnections.length > 0}
													<Tooltip content={$i18n.t('External connections')} placement="top">
														<button
															type="button"
															aria-label={$i18n.t('External connections')}
															on:click|preventDefault={() =>
																inputMenuRef?.openTab('external_connections')}
															class={pinnedToggleClass((selectedToolSourceIds ?? []).length > 0)}
														>
															<Link className="size-4" strokeWidth="1.75" />
															{#if (selectedToolSourceIds ?? []).length > 0}
																<span class="text-sm">{selectedToolSourceIds.length}</span>
															{/if}
														</button>
													</Tooltip>
												{:else if itemId === 'workspace' && workspaceMissing}
													<Tooltip
														content={`${$i18n.t('This assistant needs Workspace.')} ${$i18n.t(workspaceBlockedReason)}`}
														placement="top"
													>
														<button
															type="button"
															aria-label={$i18n.t('Workspace')}
															aria-disabled="true"
															class="{pinnedToggleClass(
																false
															)} text-amber-600 dark:text-amber-400 opacity-70"
														>
															<CommandLine className="size-4" strokeWidth="1.75" />
														</button>
													</Tooltip>
												{:else if itemId === 'workspace' && showWorkspaceButton}
													<Tooltip
														content={pinnedStateTooltip(
															$i18n.t('Workspace'),
															workspaceEnabled,
															assistantNeedsWorkspace
																? $i18n.t('Always on with this assistant')
																: workspaceEnabled
																	? $i18n.t(
																			'Make files, analyse data and draw charts in a secure workspace'
																		)
																	: $i18n.t(TOOL_OFF_DESCRIPTION)
														)}
														placement="top"
													>
														<button
															type="button"
															aria-label={$i18n.t('Workspace')}
															aria-pressed={workspaceEnabled}
															on:click|preventDefault={() =>
																inputMenuRef?.toggleFeature('workspace')}
															class={pinnedToggleClass(workspaceEnabled)}
														>
															<CommandLine className="size-4" strokeWidth="1.75" />
														</button>
													</Tooltip>
												{:else if itemId === 'tools' && showToolsButton}
													<Tooltip content={$i18n.t('Tools')} placement="top">
														<button
															type="button"
															aria-label={$i18n.t('Tools')}
															on:click|preventDefault={() => inputMenuRef?.openTab('tools')}
															class={pinnedToggleClass((selectedToolIds ?? []).length > 0)}
														>
															<Wrench className="size-4" strokeWidth="1.75" />
															{#if (selectedToolIds ?? []).length > 0}
																<span class="text-sm">{selectedToolIds.length}</span>
															{/if}
														</button>
													</Tooltip>
												{:else if itemId === 'skills' && showSkillsButton}
													<Tooltip content={$i18n.t('Skills')} placement="top">
														<button
															type="button"
															aria-label={$i18n.t('Skills')}
															on:click|preventDefault={() => inputMenuRef?.openTab('skills')}
															class={pinnedToggleClass((selectedSkillIds ?? []).length > 0)}
														>
															<Cube className="size-4" strokeWidth="1.75" />
															{#if (selectedSkillIds ?? []).length > 0}
																<span class="text-sm">{selectedSkillIds.length}</span>
															{/if}
														</button>
													</Tooltip>
												{:else if itemId.startsWith('filter:')}
													{@const pinnedFilterId = itemId.slice('filter:'.length)}
													{@const pinnedFilter = toggleFilters.find(
														(f: { id: string }) => f.id === pinnedFilterId
													)}
													{#if pinnedFilter}
														<Tooltip content={pinnedFilter?.name} placement="top">
															<button
																type="button"
																aria-label={pinnedFilter?.name}
																aria-pressed={selectedFilterIds.includes(pinnedFilterId)}
																on:click|preventDefault={() => {
																	selectedFilterIds = selectedFilterIds.includes(pinnedFilterId)
																		? selectedFilterIds.filter((id) => id !== pinnedFilterId)
																		: [...selectedFilterIds, pinnedFilterId];
																}}
																class={pinnedToggleClass(
																	selectedFilterIds.includes(pinnedFilterId)
																)}
															>
																{#if pinnedFilter?.icon}
																	<div class="size-4 items-center flex justify-center">
																		<img
																			src={pinnedFilter.icon}
																			class="size-3.5 {pinnedFilter.icon.includes('data:image/svg')
																				? 'dark:invert-[80%]'
																				: ''}"
																			style="fill: currentColor;"
																			alt={pinnedFilter.name}
																		/>
																	</div>
																{:else}
																	<Sparkles className="size-4" strokeWidth="1.75" />
																{/if}
															</button>
														</Tooltip>
													{/if}
												{/if}
											{/each}

											<!-- [Gradient] Active capabilities show in the bar above, pinned or not. -->

											{#each pendingOAuthTools as pendingTool (pendingTool.id)}
												<Tooltip content={$i18n.t('Click to connect')} placement="top">
													<button
														on:click|preventDefault={() => {
															oauthRedirectHandler(pendingTool, chatInputDraft);
														}}
														type="button"
														class="group px-2 py-[0.3125rem] flex gap-1.5 items-center text-xs rounded-full transition-colors duration-300 focus:outline-hidden max-w-full overflow-hidden
														text-amber-600 dark:text-amber-400 bg-amber-50 hover:bg-amber-100 dark:bg-amber-400/10 dark:hover:bg-amber-600/10 border border-amber-200/40 dark:border-amber-500/20"
													>
														<Wrench className="size-3.5" strokeWidth="1.75" />
														<span class="truncate">{pendingTool.name}</span>
													</button>
												</Tooltip>
											{/each}

											<!-- Terminal Server Selector -->
											{#if showTerminalSelector}
												<TerminalMenu
													bind:show={showTerminalMenu}
													disabled={generating ||
														(!!history?.currentId &&
															history.messages[history.currentId]?.done != true)}
												/>
											{/if}
										</div>
									</div>
								</div>

								<div class="self-end flex space-x-1 mr-1 min-w-0 gap-[0.03125rem]">
									<!-- [Gradient] Assistant identity sits beside the independent LLM picker. -->
									<AssistantChip editable={!history?.currentId} />
									<div class="flex min-w-0 max-w-[10rem] items-center sm:max-w-[13rem]">
										{#if pickerModels.length > 0}
											<ModelSelector
												bind:this={modelSelector}
												bind:selectedModels
												showSetDefault={!history?.currentId}
												placement="auto"
												align="end"
												triggerClassName="items-center gap-1.5 rounded-lg pl-2 pr-1.5 py-1 text-[0.8125rem] font-normal text-gray-600 transition-colors duration-100 hover:bg-gray-50/40 hover:text-gray-700 dark:text-gray-300 dark:hover:bg-gray-800/40 dark:hover:text-gray-200"
											/>
										{/if}
									</div>

									{#if hasChatVariables}
										<Tooltip content={$i18n.t('Chat Variables')} placement="top">
											<button
												type="button"
												id="chat-variables-button"
												class="flex size-[1.875rem] shrink-0 items-center justify-center rounded-full bg-transparent text-gray-500 transition-colors hover:text-gray-800 focus:outline-hidden dark:text-gray-400 dark:hover:text-gray-100"
												aria-label={$i18n.t('Chat Variables')}
												on:click={() => {
													dispatch('chatVariables');
												}}
											>
												<Knobs className="size-4" strokeWidth="1.5" />
											</button>
										</Tooltip>
									{/if}

									{#if isActive && prompt === '' && files.length === 0}
										<div class=" flex items-center">
											<Tooltip content={$i18n.t('Stop')}>
												<button
													aria-label={$i18n.t('Stop')}
													class="bg-white hover:bg-gray-100 text-gray-800 dark:bg-gray-700 dark:text-white dark:hover:bg-gray-800 transition rounded-full p-[0.3125rem]"
													on:click={() => {
														stopResponse();
													}}
												>
													<svg
														xmlns="http://www.w3.org/2000/svg"
														viewBox="0 0 24 24"
														fill="currentColor"
														class="size-5"
													>
														<path
															fill-rule="evenodd"
															d="M2.25 12c0-5.385 4.365-9.75 9.75-9.75s9.75 4.365 9.75 9.75-4.365 9.75-9.75 9.75S2.25 17.385 2.25 12zm6-2.438c0-.724.588-1.312 1.313-1.312h4.874c.725 0 1.313.588 1.313 1.313v4.874c0 .725-.588 1.313-1.313 1.313H9.564a1.312 1.312 0 01-1.313-1.313V9.564z"
															clip-rule="evenodd"
														/>
													</svg>
												</button>
											</Tooltip>
										</div>
									{:else}
										{#if !history?.currentId || history.messages[history.currentId]?.done == true}
											<!-- [Gradient] Tenant voice gate includes dictation. -->
											{#if hasFeatureAccess('voice', $_user, 'chat.stt')}
												<!-- {$i18n.t('Record voice')} -->
												<Tooltip content={$i18n.t('Dictate')}>
													<button
														id="voice-input-button"
														class=" text-gray-600 dark:text-gray-300 hover:text-gray-700 dark:hover:text-gray-200 transition rounded-full p-1.5 self-center mr-0.5"
														type="button"
														on:click={async () => {
															try {
																let stream = await navigator.mediaDevices
																	.getUserMedia({ audio: true })
																	.catch(function (err) {
																		toast.error(
																			$i18n.t(
																				`Permission denied when accessing microphone: {{error}}`,
																				{
																					error: err
																				}
																			)
																		);
																		return null;
																	});

																if (stream) {
																	recording = true;
																	const tracks = stream.getTracks();
																	tracks.forEach((track) => track.stop());
																}
																stream = null;
															} catch {
																toast.error($i18n.t('Permission denied when accessing microphone'));
															}
														}}
														aria-label="Voice Input"
													>
														<Mic className="size-[1.125rem]" />
													</button>
												</Tooltip>
											{/if}
										{/if}

										{#if hasFeatureAccess('voice_call', $_user, 'chat.call') && !embedded && prompt === '' && files.length === 0}
											<div class=" flex items-center">
												<!-- {$i18n.t('Call')} -->
												<Tooltip content={$i18n.t('Voice mode')}>
													<button
														class=" bg-black text-white hover:bg-gray-900 dark:bg-white dark:text-black dark:hover:bg-gray-100 transition rounded-full p-[0.3125rem] self-center"
														type="button"
														on:click={async () => {
															if (selectedModels.length > 1) {
																toast.error($i18n.t('Select only one model to call'));

																return;
															}

															if ($config.audio.stt.engine === 'web') {
																toast.error(
																	$i18n.t('Call feature is not supported when using Web STT engine')
																);

																return;
															}
															// check if user has access to getUserMedia
															try {
																let stream = await navigator.mediaDevices.getUserMedia({
																	audio: true
																});
																// If the user grants the permission, proceed to show the call overlay

																if (stream) {
																	const tracks = stream.getTracks();
																	tracks.forEach((track) => track.stop());
																}

																stream = null;

																if ($settings.audio?.tts?.engine === 'browser-kokoro') {
																	// If the user has not initialized the TTS worker, initialize it
																	if (!$TTSWorker) {
																		await TTSWorker.set(
																			new KokoroWorker({
																				dtype: $settings.audio?.tts?.engineConfig?.dtype ?? 'fp32'
																			})
																		);

																		await $TTSWorker.init();
																	}
																}

																showCallOverlay.set(true);
																showControls.set(true);
															} catch {
																// If the user denies the permission or an error occurs, show an error message
																toast.error(
																	$i18n.t('Permission denied when accessing media devices')
																);
															}
														}}
														aria-label={$i18n.t('Voice mode')}
													>
														<Voice className="size-5" strokeWidth="2.5" />
													</button>
												</Tooltip>
											</div>
										{:else}
											<div class=" flex items-center">
												<Tooltip
													content={uploadPending
														? $i18n.t('Waiting for upload...')
														: $i18n.t('Send message')}
												>
													<button
														id="send-message-button"
														class="{!(prompt === '' && files.length === 0) || uploadPending
															? 'bg-black text-white hover:bg-gray-900 dark:bg-white dark:text-black dark:hover:bg-gray-100 '
															: 'text-white bg-gray-200 dark:text-gray-900 dark:bg-gray-700 disabled'} transition rounded-full p-[0.3125rem] self-center"
														type="submit"
														disabled={(prompt === '' && files.length === 0) || uploadPending}
													>
														{#if uploadPending}
															<Spinner className="size-5" />
														{:else}
															<svg
																xmlns="http://www.w3.org/2000/svg"
																viewBox="0 0 16 16"
																fill="currentColor"
																class="size-5"
															>
																<path
																	fill-rule="evenodd"
																	d="M8 14a.75.75 0 0 1-.75-.75V4.56L4.03 7.78a.75.75 0 0 1-1.06-1.06l4.5-4.5a.75.75 0 0 1 1.06 0l4.5 4.5a.75.75 0 0 1-1.06 1.06L8.75 4.56v8.69A.75.75 0 0 1 8 14Z"
																	clip-rule="evenodd"
																/>
															</svg>
														{/if}
													</button>
												</Tooltip>
											</div>
										{/if}
									{/if}
								</div>
							</div>
						</div>

						{#if $config?.license_metadata?.input_footer}
							<div class=" text-xs text-gray-500 text-center line-clamp-1 marked">
								<!-- eslint-disable-next-line svelte/no-at-html-tags -- DOMPurify sanitizes the configured footer. -->
								{@html DOMPurify.sanitize(marked($config?.license_metadata?.input_footer))}
							</div>
						{:else}
							<div class="mb-0.5"></div>
						{/if}
					</form>
				</div>
			</div>
		</div>
	</div>
{/if}
