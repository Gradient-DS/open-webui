<script>
	import { getContext } from 'svelte';
	const i18n = getContext('i18n');
	import WebSearchResults from '../WebSearchResults.svelte';
	import Search from '$lib/components/icons/Search.svelte';
	import { t } from 'i18next';
	import { statusI18nParams } from './statusI18nParams';
	import TypedText from '$lib/components/common/TypedText.svelte';
	import RunningClock from '$lib/components/common/RunningClock.svelte';

	export let status = null;
	export let done = false;
	// StatusHistory is now the canonical display surface for tool activity, so
	// hidden=true entries (tool starts that used to be redundant with the
	// inline <details type="tool_calls"> marker) should still render here.
	// Callers set this to bypass the legacy `hidden` filter.
	export let forceVisible = false;
	// Set when this item is the header inside StatusHistory's collapsed-view
	// toggle button. Suppresses any nested expandable so the parent button
	// remains the sole click target.
	export let asHeader = false;
</script>

{#if forceVisible || !status?.hidden}
	<div class="status-description flex items-center gap-2 py-0.5 w-full text-left">
		{#if status?.items?.length || ((status?.action === 'web_search' || status?.action === 'fetch_url') && status?.urls)}
			<WebSearchResults {status} {asHeader}>
				<div class="flex flex-col justify-center -space-y-0.5">
					<div
						class="{(done || status?.done) === false
							? 'shimmer'
							: ''} text-[0.9375rem] line-clamp-1 text-wrap"
					>
						<!-- $i18n.t("Generating search query") -->
						<!-- $i18n.t("No search query generated") -->
						<!-- $i18n.t('Searched {{count}} sites') -->
						{#if status?.description?.includes('{{count}}')}
							{$i18n.t(status?.description, {
								count: (status?.urls || status?.items).length,
								...statusI18nParams(status, (key) => $i18n.t(key)),
								query: status?.query
							})}
						{:else if status?.description}
							{$i18n.t(status.description, {
								...statusI18nParams(status, (key) => $i18n.t(key)),
								query: status?.query
							})}
						{/if}
					</div>
				</div>
			</WebSearchResults>
		{:else if status?.action === 'knowledge_search'}
			<div class="flex flex-col justify-center -space-y-0.5">
				<div
					class="{(done || status?.done) === false
						? 'shimmer'
						: ''} text-gray-500 dark:text-gray-500 text-[0.9375rem] line-clamp-1 text-wrap"
				>
					{$i18n.t(`Searching Knowledge for "{{searchQuery}}"`, {
						searchQuery: status.query
					})}
				</div>
			</div>
		{:else if status?.action === 'web_search_queries_generated' && status?.queries}
			<div class="flex flex-col justify-center -space-y-0.5">
				<div
					class="{(done || status?.done) === false
						? 'shimmer'
						: ''} text-gray-500 dark:text-gray-500 text-[0.9375rem] line-clamp-1 text-wrap"
				>
					{$i18n.t(`Searching`)}
				</div>

				<div class=" flex gap-1 flex-wrap mt-2">
					{#each status.queries as query, idx (query)}
						<div
							class="bg-gray-50 dark:bg-gray-850 flex rounded-lg py-1 px-2 items-center gap-1 text-xs"
						>
							<div>
								<Search className="size-3" />
							</div>

							<span class="line-clamp-1">
								{query}
							</span>
						</div>
					{/each}
				</div>
			</div>
		{:else if status?.action === 'queries_generated' && status?.queries}
			<div class="flex flex-col justify-center -space-y-0.5">
				<div
					class="{(done || status?.done) === false
						? 'shimmer'
						: ''} text-gray-500 dark:text-gray-500 text-[0.9375rem] line-clamp-1 text-wrap"
				>
					{$i18n.t(`Querying`)}
				</div>

				<div class=" flex gap-1 flex-wrap mt-2">
					{#each status.queries as query, idx (query)}
						<div
							class="bg-gray-50 dark:bg-gray-850 flex rounded-lg py-1 px-2 items-center gap-1 text-xs"
						>
							<div>
								<Search className="size-3" />
							</div>

							<span class="line-clamp-1">
								{query}
							</span>
						</div>
					{/each}
				</div>
			</div>
		{:else if status?.action === 'sources_retrieved' && status?.count !== undefined}
			<div class="flex flex-col justify-center -space-y-0.5">
				<div
					class="{(done || status?.done) === false
						? 'shimmer'
						: ''} text-gray-500 dark:text-gray-500 text-[0.9375rem] line-clamp-1 text-wrap"
				>
					{#if status.count === 0}
						{$i18n.t('No sources found')}
					{:else if status.count === 1}
						{$i18n.t('Retrieved 1 source')}
					{:else}
						<!-- {$i18n.t('Source')} -->
						<!-- {$i18n.t('No source available')} -->
						<!-- {$i18n.t('No distance available')} -->
						<!-- {$i18n.t('Retrieved {{count}} sources')} -->
						{$i18n.t('Retrieved {{count}} sources', {
							count: status.count
						})}
					{/if}
				</div>
			</div>
		{:else}
			<div class="flex flex-col justify-center -space-y-0.5">
				<div
					class="{(done || status?.done) === false
						? 'shimmer'
						: ''} text-gray-500 dark:text-gray-500 text-[0.9375rem] line-clamp-1 text-wrap"
				>
					<!-- Parser hints for translation keys emitted by the agent under emit_translatable_status=true. -->
					<!-- $i18n.t("Searching {{collection_name}} for \"{{query}}\"...") -->
					<!-- $i18n.t("Searching {{doc_title}} for \"{{query}}\"...") -->
					<!-- $i18n.t("Finding documents in {{collection_name}} for \"{{query}}\"...") -->
					<!-- $i18n.t("Listing documents in {{collection_name}}...") -->
					<!-- $i18n.t("Listing accessible knowledge bases...") -->
					<!-- $i18n.t("Searching knowledge bases for \"{{query}}\"...") -->
					<!-- $i18n.t("Searching all knowledge bases for \"{{query}}\"...") -->
					<!-- $i18n.t("Searching for \"{{query}}\"...") -->
					<!-- $i18n.t("Reading {{doc_title}}...") -->
					<!-- $i18n.t("Read {{doc_title}}") -->
					<!-- $i18n.t("Searched {{collection_name}} for \"{{query}}\": {{passages}} passages in {{documents}} documents") -->
					<!-- $i18n.t("Searched all knowledge bases for \"{{query}}\": {{passages}} passages in {{documents}} documents") -->
					<!-- $i18n.t("Searched for \"{{query}}\": {{passages}} passages in {{documents}} documents") -->
					<!-- $i18n.t("Found {{documents}} documents in {{collection_name}} for \"{{query}}\"") -->
					<!-- $i18n.t("Found {{documents}} documents for \"{{query}}\"") -->
					<!-- $i18n.t("Listed {{documents}} documents in {{collection_name}}") -->
					<!-- $i18n.t("Listed {{documents}} documents") -->
					<!-- $i18n.t("Summarizing {{doc_title}}...") -->
					<!-- $i18n.t("Asking user...") -->
					<!-- $i18n.t("Searching the web for \"{{query}}\"...") -->
					<!-- $i18n.t("Fetching web pages...") -->
					<!-- $i18n.t("Searching the Groene Kennisnet knowledge base for \"{{query}}\"...") -->
					<!-- $i18n.t("Fetching and reading web pages...") -->
					<!-- $i18n.t("Researching files for \"{{query}}\"...") -->
					<!-- $i18n.t("Researching the web for \"{{query}}\"...") -->
					<!-- $i18n.t("{{count}} results in {{source}}") -->
					<!-- $i18n.t("Searches planned") -->
					<!-- $i18n.t("Analyzing the question...") -->
					<!-- $i18n.t("Planning the search strategy...") -->
					<!-- $i18n.t("Searching the documents...") -->
					<!-- $i18n.t("Assessing the gathered information...") -->
					<!-- $i18n.t("Searched the web for \"{{query}}\": {{results}} results") -->
					<!-- $i18n.t("Reading {{url}}...") -->
					<!-- $i18n.t("Read {{title}} ({{url}})") -->
					<!-- $i18n.t("Read {{url}}") -->
					<!-- $i18n.t("Looking back at earlier results...") -->
					<!-- $i18n.t("Looked back at earlier results") -->
					<!-- $i18n.t("Searching the knowledge base…") -->
					<!-- $i18n.t("Running {{tool}}…") -->
					<!-- $i18n.t("Ran {{tool}}") -->
					<!-- $i18n.t("Could not open document") -->
					<!-- Labels utils/agent_v2.py (_GENERIC, _NAMED) gives a tool without a declared status. -->
					<!-- $i18n.t("Searched the knowledge base") -->
					<!-- $i18n.t("Finding documents…") -->
					<!-- $i18n.t("Found documents") -->
					<!-- $i18n.t("Listing documents…") -->
					<!-- $i18n.t("Listed documents") -->
					<!-- $i18n.t("Opening document: {{title}}") -->
					<!-- $i18n.t("Opened document: {{title}}") -->
					<!-- $i18n.t("Searching the web…") -->
					<!-- $i18n.t("Searched the web") -->
					<!-- $i18n.t("Read web pages") -->
					<!-- [Claude] GRA-1006: the tool search and a refused call's answer (`found`), declared by
					     soev-api and in _GENERIC, and soev-api's line for an outside tool source. -->
					<!-- $i18n.t("Searching for tools...") -->
					<!-- $i18n.t("Searched for tools") -->
					<!-- $i18n.t("Could not search for tools") -->
					<!-- $i18n.t("Loading the tool...") -->
					<!-- $i18n.t("Loaded the tool") -->
					<!-- $i18n.t("Could not load the tool") -->
					<!-- $i18n.t("Reading the tool source...") -->
					<!-- $i18n.t("Read the tool source") -->
					<!-- $i18n.t("Could not read the tool source") -->
					{#if status?.description}
						{$i18n.t(
							status.description,
							/* statusI18nParams strips `query` and `count` (both reserved for
							   per-action branches). Re-add them here for templates in the
							   generic branch that use them as placeholders. */
							{
								...statusI18nParams(status, (key) => $i18n.t(key)),
								query: status?.query,
								count: status?.count
							}
						)}
					{/if}
				</div>
				<!-- [Gradient] A rolled subagent's time running, steps taken and current step, under its
				     delegation's line while it runs. -->
				{#if (status?.step?.description || status?.started_at) && (done || status?.done) === false}
					<div class="text-gray-400 dark:text-gray-500 text-xs line-clamp-1 pt-0.5">
						{#if status?.started_at}
							<RunningClock since={status.started_at} />
							{#if status?.steps}
								· {$i18n.t('{{count}} steps', { count: status.steps })}
							{/if}
							{#if status?.step?.description}·{/if}
						{/if}
						{#if status?.step?.description}
							<TypedText
								text={$i18n.t(
									status.step.description,
									statusI18nParams(status.step, (key) => $i18n.t(key))
								)}
							/>
						{/if}
					</div>
				{/if}
			</div>
		{/if}
	</div>
{/if}
