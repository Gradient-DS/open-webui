<script lang="ts">
	import { getContext, onMount, tick } from 'svelte';
	import { goto } from '$app/navigation';
	import { toast } from 'svelte-sonner';
	import { config, models, settings, user, pinnedModels } from '$lib/stores';
	import { WEBUI_BASE_URL } from '$lib/constants';
	import { updateUserSettings } from '$lib/apis/users';
	import {
		togglesFromMeta,
		applyToggles,
		type AssistantToggles
	} from '$lib/utils/assistantCapabilities';

	import Knowledge from './Knowledge.svelte';
	import CapabilityToggles from './Simple/CapabilityToggles.svelte';
	import { defaultLLMId, pickableLLMs } from '$lib/utils/assistants';
	import AccessControlModal from '$lib/components/workspace/common/AccessControlModal.svelte';
	import LockClosed from '$lib/components/icons/LockClosed.svelte';
	import Pin from '$lib/components/icons/Pin.svelte';
	import PinSlash from '$lib/components/icons/PinSlash.svelte';

	const i18n = getContext<import('svelte/store').Writable<import('i18next').i18n>>('i18n');

	// model = existing model when editing; null when creating fresh.
	export let model: any = null;
	export let edit = false;
	// options.skipNavigate lets callers persist without the parent route
	// navigating away — used by the "+ Add knowledge" flow, which saves
	// the assistant then navigates to the KB-create flow itself.
	export let onSubmit: (
		info: any,
		options?: { skipNavigate?: boolean }
	) => Promise<boolean | void> | boolean | void;

	let loaded = false;
	let loading = false;
	// Snapshot of the field values at "saved" baseline. After onMount
	// it's the just-loaded values; after a successful save
	// it's the values that were just persisted. isDirty diffs the live
	// snapshot against this baseline to drive the Save button.
	let savedSnapshot: string | null = null;
	// Whether the assistant has been saved at least once in this
	// session — drives Share button visibility (we don't want Share to
	// appear before there's anything to share).
	let hasBeenSaved = false;

	// Edited-in-the-simple-view fields:
	let id = '';
	let name = '';
	let description = '';
	let system = '';
	let defaultModelId = '';
	let profileImageUrl = `${WEBUI_BASE_URL}/static/favicon.png`;
	let knowledge: any[] = [];
	let toggles: AssistantToggles = togglesFromMeta({});
	let accessGrants: any[] = [];

	// [Gradient] Sidebar pin, right here in the assistant editor: the
	// model selector (upstream's pin surface) is hidden behind the agent
	// picker, so this is the one place a user can reach the toggle.
	// Effective pins include admin defaults, with the same handler shape as the
	// workspace list's pinModelHandler.
	$: isPinned = $pinnedModels.includes(id);

	const pinModelHandler = async () => {
		let nextPinnedModels: string[] = [...$pinnedModels];

		if (nextPinnedModels.includes(id)) {
			nextPinnedModels = nextPinnedModels.filter((modelId) => modelId !== id);
		} else {
			nextPinnedModels = [...new Set([...nextPinnedModels, id])];
		}

		settings.set({ ...$settings, pinnedModels: nextPinnedModels });
		await updateUserSettings(localStorage.token, { ui: $settings });
	};
	// The full original model — the merge base. Advanced-only fields
	// (params, base_model_id, toolIds, data_warnings, ...) live here
	// untouched and are carried through on save.
	let mergeBase: any = { meta: {}, params: {} };

	let showAccessControlModal = false;

	// [Gradient] Evaluate the live assistant, including preserved tool ids and edited knowledge.
	$: availableDefaultModels = pickableLLMs($models, {
		id,
		info: {
			base_model_id: mergeBase.base_model_id ?? '',
			meta: applyToggles({ ...mergeBase.meta, knowledge }, toggles)
		}
	});
	$: if (defaultModelId && !availableDefaultModels.some((model) => model.id === defaultModelId)) {
		defaultModelId = '';
	}

	const slugify = (s: string) =>
		s
			.toLowerCase()
			.trim()
			.replace(/[^a-z0-9]+/g, '-')
			.replace(/^-+|-+$/g, '');

	/**
	 * Slugify the name and avoid colliding with an existing model id.
	 * Appends a short random suffix only when a clean slug would clash —
	 * keeps the URL pretty for first-of-its-kind names.
	 */
	const uniqueSlug = (base: string): string => {
		const slug = slugify(base);
		if (!slug) return slug;
		if (!$models.find((m: any) => m?.id === slug)) return slug;
		return `${slug}-${crypto.randomUUID().slice(0, 6)}`;
	};

	// The legacy marker distinguishes an assistant from an admin override row.
	const computeDefaultBaseModelId = (): string =>
		defaultLLMId(
			$models,
			($config?.default_models || '').split(',').map((id) => id.trim())
		);

	onMount(async () => {
		if (model) {
			mergeBase = JSON.parse(JSON.stringify(model));
			id = model.id;
			name = model.name ?? '';
			description = model?.meta?.description ?? '';
			system = model?.params?.system ?? '';
			defaultModelId = model?.meta?.defaultModelId ?? '';
			profileImageUrl = model?.meta?.profile_image_url ?? profileImageUrl;
			knowledge = model?.meta?.knowledge ?? [];
			toggles = togglesFromMeta(model?.meta ?? {});
			accessGrants = model?.access_grants ?? [];
		}
		await tick();
		savedSnapshot = _snapshot();
		hasBeenSaved = edit;
		loaded = true;
	});

	/** Serialise the editable fields for dirty-state diffing. */
	const _snapshot = () =>
		JSON.stringify({
			id,
			name,
			description,
			system,
			defaultModelId,
			profileImageUrl,
			knowledge,
			toggles,
			accessGrants
		});

	// Reactive dirty state — recomputes whenever any tracked field
	// changes. When savedSnapshot is null (mid-mount) we treat as not
	// dirty so the button doesn't flash in.
	$: liveSnapshot = JSON.stringify({
		id,
		name,
		description,
		system,
		defaultModelId,
		profileImageUrl,
		knowledge,
		toggles,
		accessGrants
	});
	$: isDirty = savedSnapshot !== null && liveSnapshot !== savedSnapshot;

	const submitHandler = async (options: { skipNavigate?: boolean } = {}): Promise<boolean> => {
		if (name.trim() === '') {
			toast.error($i18n.t('Name is required.'));
			return false;
		}
		if (id.trim() === '') {
			id = uniqueSlug(name);
		}
		if (knowledge.some((item) => item.status === 'uploading')) {
			toast.error($i18n.t('Please wait until all files are uploaded.'));
			return false;
		}

		loading = true;

		// Deep-copy the merge base so advanced fields survive untouched.
		const info: any = JSON.parse(JSON.stringify(mergeBase));
		info.id = id;
		info.name = name;
		info.meta = info.meta ?? {};
		delete info.meta.skillIds;
		info.params = info.params ?? {};

		// The chat's model picker chooses the LLM; base_model_id only marks
		// the row as an assistant (see isAssistant).
		info.base_model_id ||= computeDefaultBaseModelId();
		if (!info.base_model_id) {
			toast.error($i18n.t('Base Model is required.'));
			loading = false;
			return false;
		}

		info.meta.profile_image_url = profileImageUrl;
		info.meta.description = description.trim() === '' ? null : description;
		info.params.system = system.trim() === '' ? null : system;
		if (defaultModelId) {
			info.meta.defaultModelId = defaultModelId;
		} else {
			delete info.meta.defaultModelId;
		}

		if (knowledge.length > 0) {
			info.meta.knowledge = knowledge;
		} else {
			delete info.meta.knowledge;
		}

		// Expand the six toggles into capabilities/defaultFeatureIds/builtinTools
		// without clobbering any other meta field.
		info.meta = applyToggles(info.meta, toggles);
		info.access_grants = accessGrants;

		if ((await onSubmit(info, options)) === false) {
			loading = false;
			return false;
		}
		// Reset the dirty baseline to the values we just persisted, so
		// the Save button disappears until the user makes a new edit.
		savedSnapshot = _snapshot();
		hasBeenSaved = true;
		mergeBase = info;
		loading = false;
		return true;
	};

	/**
	 * "New Knowledge" in the Knowledge dropdown: persist the assistant (so
	 * it has a stable id and keeps any unsaved edits), then navigate to the
	 * normal KB-create flow for the chosen ``type`` (local or a cloud-sync
	 * provider) with a returnTo back to this assistant's edit page. The KB
	 * detail page surfaces a "Back to assistant" affordance that returns
	 * here with ``?selectKb=<id>``, which the edit route attaches.
	 */
	const createKnowledgeFlow = async (type: string = 'local') => {
		if (name.trim() === '') {
			toast.error($i18n.t('Name your assistant first'));
			return;
		}
		const saved = await submitHandler({ skipNavigate: true });
		if (!saved) return;
		const returnTo = `/workspace/models/edit?id=${encodeURIComponent(id)}`;
		goto(
			`/workspace/knowledge/create?type=${encodeURIComponent(type)}&returnTo=${encodeURIComponent(returnTo)}`
		);
	};
</script>

{#if loaded}
	<AccessControlModal
		bind:show={showAccessControlModal}
		modelId={edit || hasBeenSaved ? id || null : null}
		bind:accessGrants
		accessRoles={['read', 'write']}
		share={$user?.permissions?.sharing?.models}
		sharePublic={$user?.permissions?.sharing?.public_models}
		shareUsers={$user?.permissions?.access_grants?.allow_users ?? true}
	/>

	<div class="flex flex-col gap-5 max-w-3xl mx-auto w-full p-1">
		<div class="flex flex-wrap items-center justify-between gap-2">
			<div class="text-lg font-medium whitespace-nowrap">
				{edit ? $i18n.t('Edit assistant') : $i18n.t('New assistant')}
			</div>
			<div class="flex flex-wrap gap-1.5">
				{#if (edit || hasBeenSaved) && id}
					<button
						class="bg-gray-50 shrink-0 hover:bg-gray-100 text-black dark:bg-gray-850 dark:hover:bg-gray-800 dark:text-white transition px-2 py-1 rounded-full flex gap-1 items-center"
						type="button"
						aria-pressed={isPinned}
						on:click={pinModelHandler}
					>
						{#if isPinned}
							<PinSlash strokeWidth="2.5" className="size-3.5 shrink-0" />
							<div class="text-sm font-medium shrink-0">{$i18n.t('Hide from Sidebar')}</div>
						{:else}
							<Pin strokeWidth="2.5" className="size-3.5 shrink-0" />
							<div class="text-sm font-medium shrink-0">{$i18n.t('Keep in Sidebar')}</div>
						{/if}
					</button>
				{/if}
				{#if edit || hasBeenSaved}
					<button
						class="bg-gray-50 shrink-0 hover:bg-gray-100 text-black dark:bg-gray-850 dark:hover:bg-gray-800 dark:text-white transition px-2 py-1 rounded-full flex gap-1 items-center"
						type="button"
						on:click={() => (showAccessControlModal = true)}
					>
						<LockClosed strokeWidth="2.5" className="size-3.5 shrink-0" />
						<div class="text-sm font-medium shrink-0">{$i18n.t('Sharing')}</div>
					</button>
				{/if}
			</div>
		</div>

		<div>
			<div class="text-xs font-medium text-gray-500 mb-1">{$i18n.t('Name')}</div>
			<input
				class="w-full rounded-lg px-3 py-2 text-sm bg-gray-50 dark:bg-gray-850 outline-hidden"
				bind:value={name}
				placeholder={$i18n.t('Name your assistant')}
			/>
		</div>

		<div>
			<div class="text-xs font-medium text-gray-500 mb-1">{$i18n.t('Description')}</div>
			<input
				class="w-full rounded-lg px-3 py-2 text-sm bg-gray-50 dark:bg-gray-850 outline-hidden"
				bind:value={description}
				placeholder={$i18n.t('What does this assistant do?')}
			/>
		</div>

		<div>
			<div class="text-xs font-medium text-gray-500 mb-1">{$i18n.t('Instructions')}</div>
			<textarea
				class="w-full rounded-lg px-3 py-2 text-sm bg-gray-50 dark:bg-gray-850 outline-hidden resize-y min-h-[7rem]"
				rows="6"
				bind:value={system}
				placeholder={$i18n.t('Tell the assistant how it should behave')}
			></textarea>
		</div>

		<!-- [Gradient] An optional starting LLM; the chat keeps its own later choices. -->
		<div>
			<label for="assistant-default-model" class="block text-xs font-medium text-gray-500 mb-1"
				>{$i18n.t('Default model')}</label
			>
			<select
				id="assistant-default-model"
				class="w-full rounded-lg px-3 py-2 text-sm bg-gray-50 dark:bg-gray-850 outline-hidden"
				bind:value={defaultModelId}
			>
				<option value="">{$i18n.t('No preference')}</option>
				{#each availableDefaultModels as model}
					<option value={model.id}>{model.name ?? model.id}</option>
				{/each}
			</select>
			<div class="text-xs text-gray-500 mt-1">
				{$i18n.t(
					'Selected when someone starts a new chat with this assistant. They can still switch model in the chat.'
				)}
			</div>
		</div>

		<div>
			<div class="text-xs font-medium text-gray-500 mb-1">{$i18n.t('Knowledge')}</div>
			<Knowledge
				bind:selectedItems={knowledge}
				allowCreate
				on:create={(e) => createKnowledgeFlow(e.detail)}
			>
				<span slot="label"></span>
			</Knowledge>
		</div>

		<div>
			<div class="text-xs font-medium text-gray-500 mb-2">{$i18n.t('What it can do')}</div>
			<CapabilityToggles bind:toggles />
		</div>

		<!-- [Gradient] Always shown, so it is clear whether there is anything left to save. -->
		<div class="flex justify-end">
			<button
				class="px-4 py-2 text-sm rounded-lg bg-black text-white dark:bg-white dark:text-black disabled:opacity-50"
				disabled={loading || !isDirty}
				on:click={() => submitHandler()}
			>
				{loading
					? $i18n.t('Saving...')
					: isDirty || !(edit || hasBeenSaved)
						? $i18n.t('Save')
						: $i18n.t('Saved')}
			</button>
		</div>
	</div>
{/if}
