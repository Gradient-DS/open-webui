<script lang="ts">
	// [Gradient] The microphone in the chatbox turns red, a waveform runs and the words type into the input.
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as i18nType } from 'i18next';

	import Mic from '$lib/components/icons/Mic.svelte';
	import Plus from '$lib/components/icons/Plus.svelte';

	const i18n = getContext<Writable<i18nType>>('i18n');
</script>

<div class="flex flex-col items-center gap-3.5 w-full max-w-sm">
	<div class="wave flex items-center gap-[3px] h-10">
		{#each [0, 1, 2, 3, 4, 5, 6, 7, 8, 9] as i}
			<b class="bar w-[3px] rounded-sm bg-sky-500" style="animation-delay: {i * 0.1}s"></b>
		{/each}
	</div>
	<div
		class="w-full flex items-center gap-2 rounded-3xl border border-gray-100 dark:border-gray-800 bg-white dark:bg-gray-850 shadow-md px-2.5 py-2"
	>
		<span
			class="size-6 shrink-0 rounded-full inline-flex items-center justify-center bg-gray-100 dark:bg-gray-800 text-gray-600 dark:text-gray-300"
		>
			<Plus className="size-3.5" strokeWidth="2" />
		</span>
		<span class="words overflow-hidden whitespace-nowrap text-xs text-gray-800 dark:text-gray-100">
			{$i18n.t('What is in the site report?')}
		</span>
		<span class="flex-1"></span>
		<span
			class="mic size-6 shrink-0 rounded-full inline-flex items-center justify-center bg-gray-100 dark:bg-gray-800 text-gray-600 dark:text-gray-300"
		>
			<Mic className="size-3.5" strokeWidth="2" />
		</span>
		<span
			class="send size-6 shrink-0 rounded-full inline-flex items-center justify-center bg-gray-900 text-white dark:bg-white dark:text-gray-900"
		>
			<svg
				class="size-3.5"
				viewBox="0 0 24 24"
				fill="none"
				stroke="currentColor"
				stroke-width="2.25"
				stroke-linecap="round"
				stroke-linejoin="round"
				aria-hidden="true"><path d="M12 19V5m-6 6 6-6 6 6" /></svg
			>
		</span>
	</div>
</div>

<style>
	.wave {
		opacity: 0;
		animation: wave 7s ease-out infinite;
	}
	.bar {
		height: 6px;
		animation: bar 1s ease-in-out infinite;
	}
	.words {
		max-width: 0;
		animation: words 7s steps(40) infinite;
	}
	.mic {
		animation: mic 7s ease-out infinite;
	}
	.send {
		opacity: 0.3;
		animation: send 7s ease-out infinite;
	}
	@keyframes wave {
		0%,
		8%,
		64%,
		100% {
			opacity: 0;
		}
		12%,
		58% {
			opacity: 1;
		}
	}
	@keyframes bar {
		50% {
			height: 34px;
		}
	}
	@keyframes words {
		0%,
		16% {
			max-width: 0;
		}
		60%,
		94% {
			max-width: 14rem;
		}
		100% {
			max-width: 0;
		}
	}
	@keyframes mic {
		9%,
		58% {
			background: rgb(220 38 38);
			color: white;
			box-shadow: 0 0 0 6px rgb(220 38 38 / 0.18);
		}
	}
	@keyframes send {
		0%,
		62%,
		100% {
			opacity: 0.3;
		}
		68%,
		94% {
			opacity: 1;
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.wave,
		.bar,
		.mic,
		.send {
			animation: none;
			opacity: 1;
		}
		.words {
			animation: none;
			max-width: 14rem;
		}
	}
</style>
