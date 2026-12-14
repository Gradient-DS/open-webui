import { liveDocumentState } from './toolState';

const featureKeys = {
	webSearchEnabled: 'web_search',
	liveDocumentsState: 'live_documents',
	liveMailState: 'live_mail',
	imageGenerationEnabled: 'image_generation',
	codeInterpreterEnabled: 'code_interpreter',
	documentWriterEnabled: 'document_writer',
	councilEnabled: 'council',
	selectedToolIds: 'tool_ids',
	selectedFilterIds: 'filter_ids'
} as const;

export type ComposerPreferences = {
	webSearchEnabled: boolean;
	liveDocumentsState: ReturnType<typeof liveDocumentState>;
	liveMailState: ReturnType<typeof liveDocumentState>;
	imageGenerationEnabled: boolean;
	codeInterpreterEnabled: boolean;
	documentWriterEnabled: boolean;
	councilEnabled: boolean;
	selectedToolIds: string[];
	selectedFilterIds: string[];
};

export function composerPreferences(
	saved: Partial<ComposerPreferences> = {},
	defaults: Partial<ComposerPreferences> = {}
): ComposerPreferences {
	const values = { ...defaults, ...saved };
	return {
		webSearchEnabled: values.webSearchEnabled ?? false,
		liveDocumentsState: liveDocumentState(values.liveDocumentsState),
		liveMailState: liveDocumentState(values.liveMailState),
		imageGenerationEnabled: values.imageGenerationEnabled ?? false,
		codeInterpreterEnabled: values.codeInterpreterEnabled ?? false,
		documentWriterEnabled: values.documentWriterEnabled ?? false,
		councilEnabled: values.councilEnabled ?? false,
		selectedToolIds: [...(values.selectedToolIds ?? [])],
		selectedFilterIds: [...(values.selectedFilterIds ?? [])]
	};
}

/**
 * [Gradient] What a new chat without an assistant starts with: the user's last choices, with mail
 * or OneDrive search off where the tenant wants it switched on per chat (`LIVE_MAIL_STARTS_OFF`,
 * `LIVE_DOCUMENTS_STARTS_OFF`).
 */
export function startingPreferences(
	saved: Partial<ComposerPreferences> = {},
	startsOff: { mail?: boolean; documents?: boolean } = {}
): ComposerPreferences {
	return composerPreferences({
		...saved,
		...(startsOff.mail ? { liveMailState: 'off' } : {}),
		...(startsOff.documents ? { liveDocumentsState: 'off' } : {})
	});
}

export function composerFeatures(preferences: ComposerPreferences): Record<string, unknown> {
	return Object.fromEntries(
		Object.entries(featureKeys).map(([key, feature]) => [
			feature,
			preferences[key as keyof ComposerPreferences]
		])
	);
}

export function composerFromFeatures(features: Record<string, unknown> = {}): ComposerPreferences {
	return composerPreferences(
		Object.fromEntries(
			Object.entries(featureKeys)
				.filter(([, feature]) => feature in features)
				.map(([key, feature]) => [key, features[feature]])
		)
	);
}
