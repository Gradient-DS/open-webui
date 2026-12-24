// [Gradient] "What's new" tour: one entry per minor soev release, its slides chosen per tenant and user. A tenant
// can show an update tour instead (WHATS_NEW_TOUR), e.g. when we upgrade it with new features.

export type WhatsNewSlide =
	| 'auto_mode'
	| 'citations'
	| 'models'
	| 'outlook'
	| 'onedrive'
	| 'meetings'
	| 'workspace'
	| 'dictation';

export type KnownModel = { match: RegExp; description: string };

export type Release = {
	/**
	 * major.minor for a release (patch releases keep their minor's tour, so 1.3.1 does not show it again), or an
	 * update tour's id. A user sees each version once.
	 */
	version: string;
	/** An update tour has no release notes: its last slide closes it. */
	notesUrl?: string;
	/** In order; each shows only when its gate (`SLIDE_GATES`) passes. */
	slides: WhatsNewSlide[];
	/** New models, announced by their provider/model id to users whose picker lists them unless the tenant names its own. */
	models: KnownModel[];
};

/** Add the next minor release at the end; the last entry is the tour users see. */
export const RELEASES: Release[] = [
	{
		version: '1.3',
		notesUrl: 'https://docs.soev.ai/docs/release-notes/v1.3.0',
		slides: ['auto_mode', 'citations', 'models', 'outlook', 'onedrive'],
		models: [
			{
				match: /glm-?5[.-]3(?!-?flash)/i,
				description: "Z.ai's newest, for complex questions"
			},
			{
				match: /glm-?5[.-]3-?flash/i,
				description: 'Fast answers to everyday questions'
			},
			{
				match: /mistral-large-4/i,
				description: 'The newest large model from Mistral AI'
			}
		]
	}
];

export const CURRENT_RELEASE = RELEASES[RELEASES.length - 1];

/**
 * Update tours, shown once to a tenant that names one in WHATS_NEW_TOUR instead of the current release's tour.
 * Reusable: each tenant names its own new models (WHATS_NEW_MODELS) and retired ones (WHATS_NEW_RETIRED) under
 * the tour's id, and every slide keeps its gate, so a tenant only sees what it has.
 */
export const TOURS: Release[] = [
	{
		version: '2026-12',
		slides: ['models', 'meetings', 'workspace', 'dictation'],
		models: [
			{ match: /gemini-4-carbon/i, description: "Google's strongest model" },
			{ match: /gemini-4-neon/i, description: 'Nearly as smart, and noticeably faster' }
		]
	}
];

/** The tour this tenant shows: its update tour when it names a known one, else the current release's. */
export function currentTour(features: Features): Release {
	const id = features?.whats_new_tour;
	return TOURS.find((tour) => tour.version === id) ?? CURRENT_RELEASE;
}

export type AnnouncedModel = { name: string; description?: string };

/** A model the tour marks as gone; `replacedBy` is the model that takes its place, if any. */
export type RetiredModel = { name: string; replacedBy?: string };

/** The tenant's retired models for this tour (WHATS_NEW_RETIRED), in the order it lists them. */
export function retiredModels(
	release: Release,
	configured?: Record<string, Record<string, string>>
): RetiredModel[] {
	return Object.entries(configured?.[release.version] ?? {}).map(([name, replacedBy]) =>
		replacedBy ? { name, replacedBy } : { name }
	);
}

type Features = Record<string, unknown> | undefined;
type User =
	| {
			role?: string;
			permissions?: { features?: Record<string, boolean>; chat?: Record<string, boolean> };
	  }
	| undefined;
type PickerModel = {
	id: string;
	name?: string;
	info?: { base_model_id?: string | null; meta?: { hidden?: boolean } } | null;
};

/**
 * The release's new models among the user's visible base models, each by its provider/model id. A tenant's own
 * list (`WHATS_NEW_MODELS`, per release) replaces the release's.
 */
export function newModels(
	release: Release,
	models: PickerModel[] | undefined,
	configured?: Record<string, string[]>
): AnnouncedModel[] {
	const visible = (models ?? []).filter(
		(model) => !model.info?.base_model_id && !model.info?.meta?.hidden
	);
	const ids = configured?.[release.version];
	if (ids) {
		return ids
			.map((id) => visible.find((model) => model.id === id))
			.filter((model) => !!model)
			.map((model) => {
				const known = release.models.find((entry) => entry.match.test(model.id));
				return { name: model.id, description: known?.description };
			});
	}
	return release.models.flatMap(({ match, description }) => {
		const model = visible.find((candidate) => match.test(candidate.id));
		return model ? [{ name: model.id, description }] : [];
	});
}

const allowed = (user: User, permission: string) =>
	user?.role === 'admin' || !!user?.permissions?.features?.[permission];

/** Which composer tools have Auto for this user: the same gates as their composer buttons. */
export function autoModeTools(features: Features, user: User) {
	return {
		webSearch: !!features?.enable_web_search && allowed(user, 'web_search'),
		documentWriter:
			!!features?.enable_document_writer &&
			features?.feature_document_writer !== false &&
			allowed(user, 'document_writer')
	};
}

type SlideContext = {
	features: Features;
	user: User;
	models: AnnouncedModel[];
	retired?: RetiredModel[];
};

const SLIDE_GATES: Record<WhatsNewSlide, (context: SlideContext) => boolean> = {
	auto_mode: ({ features, user }) => {
		const auto = autoModeTools(features, user);
		return auto.webSearch || auto.documentWriter;
	},
	citations: () => true,
	models: ({ models, retired }) => models.length > 0 || (retired?.length ?? 0) > 0,
	outlook: ({ features }) => !!features?.enable_live_mail,
	onedrive: ({ features }) => !!features?.enable_live_documents,
	// The same gates as the sidebar entry, the + menu switch and the microphone button.
	meetings: ({ features, user }) => !!features?.feature_meetings && allowed(user, 'meetings'),
	workspace: ({ features, user }) =>
		features?.feature_workspace !== false &&
		!!features?.enable_workspace &&
		allowed(user, 'workspace'),
	dictation: ({ features, user }) =>
		features?.feature_voice !== false &&
		(user?.role === 'admin' || (user?.permissions?.chat?.stt ?? true))
};

export function whatsNewSlides(release: Release, context: SlideContext): WhatsNewSlide[] {
	return release.slides.filter((slide) => SLIDE_GATES[slide](context));
}

export function shouldShowWhatsNew(
	seen: string | undefined,
	user: User,
	release: Release = CURRENT_RELEASE
): boolean {
	return ['user', 'admin'].includes(user?.role ?? '') && seen !== release.version;
}
