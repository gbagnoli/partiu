<script lang="ts">
  /* Booking emails the sync could not read (backend/email_review). Each shows
   * what was found in it — chips to click into the form — and the lines those
   * values came from. "Create trip" opens a leg form to fill by hand; "Fill
   * with AI" (when an email parser is configured) asks the LLM for a draft of the same
   * form. Nothing is saved until "Import". */
  import { emailReviewApi, tripsApi, ApiError, type ReviewCandidate, type ReviewLeg, type StructuredReservation } from '../api/client';
  import TopNav from '../components/TopNav.svelte';
  import EmptyState from '../components/EmptyState.svelte';
  import LoadingScreen from '../components/LoadingScreen.svelte';
  import { t, locale } from '../lib/i18n';
  import { toasts } from '../lib/toastStore';
  import { applyChip, highlight, type ChipKind, type LegField } from '../lib/reviewChips';

  let loading = $state(true);
  let loadError = $state('');
  let items = $state<ReviewCandidate[]>([]);
  let aiAvailable = $state(false);
  let structuredAiAvailable = $state(false);
  let aiConsent = $state(false);
  let aiMode = $state('disabled');
  let parserSamplesAvailable = $state(false);

  type SelectedReservation = StructuredReservation & { selected: boolean };
  let structured = $state<Record<string, SelectedReservation[]>>({});
  let structuredBusy = $state<Record<string, boolean>>({});
  let tripChoices = $state<Record<string, { id: string; name: string; start_date: string | null; end_date: string | null }[]>>({});
  let tripChoice = $state<Record<string, string>>({});
  let tripName = $state<Record<string, string>>({});
  let attachParserSample = $state<Record<string, boolean>>({});

  function editableReservation(item: StructuredReservation): SelectedReservation {
    if (item.type === 'flight') {
      return {
        ...item,
        booking_reference: item.booking_reference ?? '',
        flight_number: item.flight_number ?? '',
        departure_airport: item.departure_airport ?? '',
        arrival_airport: item.arrival_airport ?? '',
        departure_time: item.departure_time ?? '',
        arrival_time: item.arrival_time ?? '',
        selected: true,
      };
    }
    return {
      ...item,
      booking_reference: item.booking_reference ?? '',
      name: item.name ?? '',
      check_in: item.check_in ?? '',
      check_out: item.check_out ?? '',
      address: item.address ?? '',
      selected: true,
    };
  }

  // Per-candidate form state.
  let forms = $state<Record<string, ReviewLeg[]>>({});
  let busy = $state<Record<string, 'ai' | 'import' | ''>>({});
  let notes = $state<Record<string, { text: string; tone: 'info' | 'error' }>>({});
  let focused = $state<{ id: string; leg: number; field: LegField } | null>(null);
  // The AI's guesses the email does not support, per candidate and leg:
  // shown under the field, never filled in.
  let doubts = $state<Record<string, Record<string, string>[]>>({});

  async function load() {
    loading = true;
    try {
      const r = await emailReviewApi.list();
      items = r.items;
      aiAvailable = r.ai_available;
      structuredAiAvailable = r.structured_ai_available ?? false;
      aiConsent = r.ai_consent ?? false;
      aiMode = r.ai_mode ?? 'disabled';
      parserSamplesAvailable = r.parser_samples_available ?? false;
      for (const candidate of r.items) {
        if (candidate.ai_reservations?.length) {
          structured[candidate.id] = candidate.ai_reservations.map(editableReservation);
        }
        if (candidate.ai_reservations?.some((item) => item.type === 'stay')) {
          void loadTripChoices(candidate);
        }
      }
    } catch (e) {
      loadError = e instanceof Error ? e.message : String(e);
    } finally {
      loading = false;
    }
  }
  load();

  async function extractStructured(c: ReviewCandidate, retry = false) {
    if (structuredBusy[c.id] || !structuredAiAvailable) return;
    structuredBusy[c.id] = true;
    notes[c.id] = { text: $t(retry ? 'review.structured_retrying' : 'review.structured_running'), tone: 'info' };
    try {
      const result = await emailReviewApi.extract(c.id, retry);
      if (result.reservations.length || !c.ai_reservations?.length) {
        structured[c.id] = result.reservations.map(editableReservation);
      }
      items = items.map((item) => item.id === c.id ? {
        ...item,
        ai_outcome: result.outcome,
        ai_reservations: result.reservations.length ? result.reservations : item.ai_reservations,
        ai_warnings: result.warnings,
      } : item);
      notes[c.id] = { text: $t(`review.structured_status_${result.outcome}`), tone: result.outcome === 'error' ? 'error' : 'info' };
      if (result.reservations.some((item) => item.type === 'stay')) await loadTripChoices(c);
    } catch (e) {
      notes[c.id] = { text: e instanceof Error ? e.message : String(e), tone: 'error' };
    } finally {
      structuredBusy[c.id] = false;
    }
  }

  const canRetryStructured = (outcome: string | null | undefined) =>
    !!outcome && !['extracted', 'no_booking', 'unsupported_type', 'disabled', 'consent_required'].includes(outcome);

  async function loadTripChoices(c: ReviewCandidate) {
    const response = await tripsApi.list();
    const trips = response.trips.map(({ id, name, start_date, end_date }) => ({ id, name, start_date, end_date }));
    tripChoices[c.id] = trips;
    const selected = structured[c.id]?.filter((item) => item.selected) ?? [];
    const dateOnly = (value: string | null | undefined) => value?.slice(0, 10) ?? '';
    const dates = selected.flatMap((item) => item.type === 'stay'
      ? [dateOnly(item.check_in), dateOnly(item.check_out)]
      : [dateOnly(item.departure_time), dateOnly(item.arrival_time)]).filter(Boolean);
    const start = dates.sort()[0];
    const end = [...dates].sort().at(-1);
    const suggestion = trips.find((trip) => start && end && trip.start_date && trip.end_date &&
      trip.start_date <= end && trip.end_date >= start);
    if (suggestion && !tripChoice[c.id]) tripChoice[c.id] = suggestion.id;
    tripName[c.id] = tripName[c.id] || c.subject || $t('review.trip_default_name');
  }

  async function createTrip(c: ReviewCandidate) {
    const chosen = structured[c.id]?.filter((item) => item.selected) ?? [];
    const dates = chosen.flatMap((item) => item.type === 'stay'
      ? [item.check_in?.slice(0, 10) ?? '', item.check_out?.slice(0, 10) ?? '']
      : [item.departure_time?.slice(0, 10) ?? '', item.arrival_time?.slice(0, 10) ?? '']).filter(Boolean).sort();
    try {
      const result = await tripsApi.create({ name: tripName[c.id] || c.subject || $t('review.trip_default_name'), start_date: dates[0], end_date: dates.at(-1) });
      tripChoice[c.id] = result.id;
      await loadTripChoices(c);
      tripChoice[c.id] = result.id;
    } catch (e) {
      notes[c.id] = { text: e instanceof Error ? e.message : String(e), tone: 'error' };
    }
  }

  async function importStructured(c: ReviewCandidate) {
    if (structuredBusy[c.id]) return;
    const selected = structured[c.id]?.filter((item) => item.selected) ?? [];
    if (!selected.length) return;
    const hasStay = selected.some((item) => item.type === 'stay');
    if (hasStay && !tripChoice[c.id]) {
      notes[c.id] = { text: $t('review.choose_trip_for_stay'), tone: 'error' };
      return;
    }
    structuredBusy[c.id] = true;
    try {
      const clean = selected.map(({ selected: _chosen, ...item }) => item);
      const result = await emailReviewApi.importReservations(c.id, clean, tripChoice[c.id] || null, attachParserSample[c.id] ?? false);
      items = items.filter((item) => item.id !== c.id);
      toasts.show($t('review.structured_imported', { values: { count: result.flight_ids.length + result.stay_ids.length } }), 'success');
      if (result.trip_ids[0]) window.location.hash = `/trips/${result.trip_ids[0]}`;
    } catch (e) {
      notes[c.id] = { text: e instanceof Error ? e.message : String(e), tone: 'error' };
    } finally {
      structuredBusy[c.id] = false;
    }
  }

  const emptyLeg = (ref: string | null): ReviewLeg => ({
    flight_number: '',
    departure_airport: '',
    arrival_airport: '',
    departure_datetime: '',
    arrival_datetime: '',
    booking_reference: ref ?? '',
  });

  function openForm(c: ReviewCandidate) {
    doubts[c.id] = [];
    forms[c.id] = [emptyLeg(c.hints.booking_reference)];
    notes[c.id] = { text: '', tone: 'info' };
  }

  function removeLeg(id: string, index: number) {
    forms[id].splice(index, 1);
    doubts[id]?.splice(index, 1);
    // The focused field may have pointed at the removed row or past the end.
    if (focused?.id === id) focused = null;
  }

  // Bumped by Cancel, so an AI answer that arrives afterwards is dropped
  // instead of reopening the form the user just closed.
  let generation = $state<Record<string, number>>({});

  function cancelForm(id: string) {
    // An import cannot be called back once sent; Cancel only stops an AI draft.
    if (busy[id] === 'import') return;
    generation[id] = (generation[id] ?? 0) + 1;
    delete forms[id];
    if (focused?.id === id) focused = null;
    notes[id] = { text: '', tone: 'info' };
    busy[id] = '';
  }

  async function fillWithAi(c: ReviewCandidate) {
    if (busy[c.id]) return;
    const mine = (generation[c.id] = (generation[c.id] ?? 0) + 1);
    busy[c.id] = 'ai';
    notes[c.id] = { text: $t('review.ai_running'), tone: 'info' };
    try {
      const { legs } = await emailReviewApi.draft(c.id);
      if (generation[c.id] !== mine) return;
      if (legs.length) {
        doubts[c.id] = legs.map((l) => l.doubts ?? {});
        forms[c.id] = legs.map(({ doubts: _d, ...l }) => ({ ...l, booking_reference: l.booking_reference || c.hints.booking_reference || '' }));
        notes[c.id] = { text: $t('review.ai_check'), tone: 'info' };
      } else {
        forms[c.id] = forms[c.id] ?? [emptyLeg(c.hints.booking_reference)];
        notes[c.id] = { text: $t('review.ai_nothing'), tone: 'info' };
      }
    } catch (e) {
      if (generation[c.id] !== mine) return;
      forms[c.id] = forms[c.id] ?? [emptyLeg(c.hints.booking_reference)];
      const text =
        e instanceof ApiError && e.code === 'ai_unreachable'
          ? $t('review.ai_unreachable')
          : e instanceof Error
            ? e.message
            : String(e);
      notes[c.id] = { text, tone: 'error' };
    } finally {
      if (generation[c.id] === mine) busy[c.id] = '';
    }
  }

  function chip(c: ReviewCandidate, kind: ChipKind, value: string) {
    if (!forms[c.id]) openForm(c);
    const target = focused && focused.id === c.id ? focused : null;
    const legs = forms[c.id];
    if (kind === 'ref') {
      legs.forEach((l) => (l.booking_reference = value));
      return;
    }
    if (!target) return;
    const leg = legs[target.leg];
    if (!leg) return;
    const emailDate = c.email_date ? c.email_date.slice(0, 10) : undefined;
    const next = applyChip(target.field, leg[target.field], kind, value, emailDate);
    if (next !== null) leg[target.field] = next;
  }

  async function doImport(c: ReviewCandidate) {
    if (busy[c.id]) return;
    busy[c.id] = 'import';
    try {
      const legs = forms[c.id].map((l) => ({
        ...l,
        flight_number: l.flight_number.trim(),
        departure_airport: l.departure_airport.trim().toUpperCase(),
        arrival_airport: l.arrival_airport.trim().toUpperCase(),
      }));
      const r = await emailReviewApi.importLegs(c.id, legs);
      items = items.filter((i) => i.id !== c.id);
      toasts.show($t('review.imported', { values: { count: r.flight_ids.length } }), 'success');
      if (r.trip_ids[0]) window.location.hash = `/trips/${r.trip_ids[0]}`;
    } catch (e) {
      const msg = e instanceof ApiError || e instanceof Error ? e.message : String(e);
      notes[c.id] = { text: msg, tone: 'error' };
    } finally {
      busy[c.id] = '';
    }
  }

  async function dismiss(c: ReviewCandidate) {
    await emailReviewApi.dismiss(c.id);
    items = items.filter((i) => i.id !== c.id);
  }

  function domainOf(sender: string | null): string {
    return (sender ?? '').match(/@([\w.-]+)/)?.[1] ?? (sender ?? '');
  }

  async function ignoreSender(c: ReviewCandidate) {
    const domain = domainOf(c.sender);
    if (!confirm($t('review.ignore_confirm', { values: { domain } }))) return;
    await emailReviewApi.ignoreSender(c.id);
    // Same rule as the server: the domain itself or any subdomain of it.
    const d = domain.toLowerCase();
    items = items.filter((i) => {
      const own = domainOf(i.sender).toLowerCase();
      return own !== d && !own.endsWith('.' + d);
    });
  }

  function formatDate(iso: string | null): string {
    if (!iso) return '';
    try {
      return new Date(iso).toLocaleDateString($locale ?? undefined, {
        day: 'numeric',
        month: 'short',
        year: 'numeric',
      });
    } catch {
      return iso.slice(0, 10);
    }
  }

  const needles = (c: ReviewCandidate) => [
    ...c.hints.flight_numbers,
    ...c.hints.airports,
    ...(c.hints.booking_reference ? [c.hints.booking_reference] : []),
  ];

  const isFocused = (id: string, leg: number, field: LegField) =>
    focused?.id === id && focused.leg === leg && focused.field === field;
</script>

<TopNav title={$t('review.title')} backHref="#/trips" />

<div class="main-content review-page">
  {#if loading}
    <LoadingScreen message="" />
  {:else if loadError}
    <EmptyState icon="⚠️" title={$t('review.load_error')} description={loadError} />
  {:else if items.length === 0}
    <EmptyState icon="✉️" title={$t('review.empty_title')} description={$t('review.empty_desc')} />
  {:else}
    <p class="review-intro">{$t('review.intro')}</p>
    {#if !aiAvailable}
      <p class="form-hint review-ai-hint" data-testid="ai-unavailable">✨ {$t('review.ai_unavailable')}</p>
    {/if}

    {#each items as c (c.id)}
      <article class="trip-section review-card" data-testid="review-card">
        <header class="review-head">
          <h2 class="review-subject">{c.subject}</h2>
          <div class="review-meta">
            <span class="review-sender">{c.sender}</span>
            {#if c.email_date}<span aria-hidden="true">·</span><span>{formatDate(c.email_date)}</span>{/if}
          </div>
        </header>

        <section class="review-found">
          <div class="review-label">{$t('review.found')}</div>
          <div class="chip-groups">
            {#each [
              ['review.flight_numbers', 'flight', c.hints.flight_numbers],
              ['review.airports', 'airport', c.hints.airports],
              ['review.dates', 'date', c.hints.dates],
              ['review.times', 'time', c.hints.times],
            ] as [label, kind, values] (label)}
              {#if (values as string[]).length}
                <div class="chip-group">
                  <span class="chip-group-label">{$t(label as string)}</span>
                  {#each values as string[] as v (v)}
                    <button type="button" class="chip" class:mono={kind !== 'date'} onclick={() => chip(c, kind as ChipKind, v)}>{v}</button>
                  {/each}
                </div>
              {/if}
            {/each}
            {#if c.hints.booking_reference}
              <div class="chip-group">
                <span class="chip-group-label">{$t('review.booking_ref')}</span>
                <button type="button" class="chip mono" onclick={() => chip(c, 'ref', c.hints.booking_reference!)}>{c.hints.booking_reference}</button>
              </div>
            {/if}
          </div>
          {#if forms[c.id]}<p class="form-hint">{$t('review.found_hint')}</p>{/if}
        </section>

        {#if c.hints.excerpt.length}
          <details class="review-excerpt" open={!forms[c.id]}>
            <summary class="review-label">{$t('review.excerpt')}</summary>
            <div class="excerpt-lines">
              {#each c.hints.excerpt as line, i (i)}
                <div class="excerpt-line">
                  {#each highlight(line, needles(c)) as part, j (j)}{#if part.hit}<mark>{part.text}</mark>{:else}{part.text}{/if}{/each}
                </div>
              {/each}
            </div>
          </details>
        {/if}

        {#if notes[c.id]?.text}
          <p class={notes[c.id].tone === 'error' ? 'form-error' : 'form-hint review-note'}>
            {#if busy[c.id] === 'ai'}<span class="spinner"></span>{/if}
            {notes[c.id].text}
          </p>
        {/if}

        {#if structuredAiAvailable || structured[c.id]?.length}
          <section class="structured-review" aria-label={$t('review.structured_title')}>
            {#if structuredAiAvailable}
              <p class="structured-disclosure">{$t('review.structured_disclosure')}</p>
            {/if}
            <div class="structured-head">
              <h3>{$t('review.structured_title')}</h3>
              {#if structuredAiAvailable}
                <button
                  type="button"
                  class="btn btn-secondary btn-sm"
                  data-testid="structured-extract"
                  disabled={structuredBusy[c.id]}
                  onclick={() => extractStructured(c, canRetryStructured(c.ai_outcome))}
                >
                  {structuredBusy[c.id]
                    ? $t('review.structured_running')
                    : canRetryStructured(c.ai_outcome)
                      ? $t('review.structured_retry')
                      : $t('review.structured_extract')}
                </button>
              {/if}
            </div>
            {#if c.ai_outcome}
              <p class="form-hint" data-testid="structured-status">{$t(`review.structured_status_${c.ai_outcome}`)}</p>
            {/if}
            {#if c.ai_warnings?.length}
              <ul class="structured-warnings" data-testid="structured-warnings">
                {#each c.ai_warnings as warning, wi (wi)}<li>{warning}</li>{/each}
              </ul>
            {/if}
            {#each structured[c.id] ?? [] as reservation, ri (ri)}
              <fieldset class="reservation-card" data-testid="reservation-card">
                <legend>
                  <label><input type="checkbox" bind:checked={reservation.selected} />
                    {$t(reservation.type === 'flight' ? 'review.reservation_flight' : 'review.reservation_stay', { values: { n: ri + 1 } })}
                  </label>
                </legend>
                <label class="reservation-field">{$t('review.booking_ref')}
                  <input class="form-input mono" bind:value={reservation.booking_reference} />
                </label>
                {#if reservation.type === 'flight'}
                  <div class="form-row">
                    <label class="reservation-field">{$t('review.flight_number')}<input class="form-input mono" bind:value={reservation.flight_number} /></label>
                    <label class="reservation-field">{$t('review.from')}<input class="form-input mono" maxlength="3" bind:value={reservation.departure_airport} /></label>
                    <label class="reservation-field">{$t('review.to')}<input class="form-input mono" maxlength="3" bind:value={reservation.arrival_airport} /></label>
                  </div>
                  <div class="form-row">
                    <label class="reservation-field">{$t('review.departure')}<input class="form-input" type="datetime-local" bind:value={reservation.departure_time} /></label>
                    <label class="reservation-field">{$t('review.arrival')}<input class="form-input" type="datetime-local" bind:value={reservation.arrival_time} /></label>
                  </div>
                {:else}
                  <label class="reservation-field">{$t('review.stay_name')}<input class="form-input" bind:value={reservation.name} /></label>
                  <label class="reservation-field">{$t('review.stay_address')}<input class="form-input" bind:value={reservation.address} /></label>
                  <div class="form-row">
                    <label class="reservation-field">{$t('review.check_in')}<input class="form-input" type="datetime-local" bind:value={reservation.check_in} /></label>
                    <label class="reservation-field">{$t('review.check_out')}<input class="form-input" type="datetime-local" bind:value={reservation.check_out} /></label>
                  </div>
                {/if}
              </fieldset>
            {/each}
            {#if (structured[c.id] ?? []).some((reservation) => reservation.selected && reservation.type === 'stay')}
              <div class="trip-target">
                <label class="reservation-field">{$t('review.trip_select')}
                  <select class="form-input" bind:value={tripChoice[c.id]}>
                    <option value="">{$t('review.trip_select_placeholder')}</option>
                    {#each tripChoices[c.id] ?? [] as trip (trip.id)}
                      <option value={trip.id}>{trip.name}{trip.start_date ? ` · ${trip.start_date}` : ''}</option>
                    {/each}
                  </select>
                </label>
                <div class="form-row">
                  <label class="reservation-field">{$t('review.trip_new_name')}<input class="form-input" bind:value={tripName[c.id]} /></label>
                  <button type="button" class="btn btn-secondary btn-sm" onclick={() => createTrip(c)}>{$t('review.trip_create')}</button>
                </div>
              </div>
            {/if}
            {#if structured[c.id]?.some((reservation) => reservation.selected)}
              {#if parserSamplesAvailable}
                <label class="parser-sample-optin"><input type="checkbox" bind:checked={attachParserSample[c.id]} /> {$t('review.attach_parser_sample')}</label>
              {/if}
              <button type="button" class="btn btn-primary btn-sm" disabled={structuredBusy[c.id]} onclick={() => importStructured(c)}>
                {structuredBusy[c.id] ? $t('review.importing') : $t('review.import_selected')}
              </button>
            {/if}
          </section>
        {:else if aiMode !== 'disabled' && !aiConsent}
          <p class="form-hint review-ai-hint">{$t('review.structured_consent_required')} <a href="#/settings">{$t('review.open_settings')}</a></p>
        {/if}

        {#if forms[c.id]}
          <div class="review-form">
            {#each forms[c.id] as leg, li (li)}
              <fieldset class="review-leg">
                <legend>{$t('review.flight', { values: { n: li + 1 } })}</legend>
                <div class="form-row">
                  <div class="form-field">
                    <label class="form-label" for="fn-{c.id}-{li}">{$t('review.flight_number')}</label>
                    <input id="fn-{c.id}-{li}" class="form-input mono" class:target={isFocused(c.id, li, 'flight_number')} bind:value={leg.flight_number} onfocus={() => (focused = { id: c.id, leg: li, field: 'flight_number' })} />
                    {#if doubts[c.id]?.[li]?.flight_number}<p class="doubt">{$t('review.ai_guess', { values: { value: doubts[c.id][li].flight_number } })}</p>{/if}
                  </div>
                  <div class="form-field airport-field">
                    <label class="form-label" for="from-{c.id}-{li}">{$t('review.from')}</label>
                    <input id="from-{c.id}-{li}" class="form-input mono" class:target={isFocused(c.id, li, 'departure_airport')} bind:value={leg.departure_airport} maxlength="3" onfocus={() => (focused = { id: c.id, leg: li, field: 'departure_airport' })} />
                    {#if doubts[c.id]?.[li]?.departure_airport}<p class="doubt">{$t('review.ai_guess', { values: { value: doubts[c.id][li].departure_airport } })}</p>{/if}
                  </div>
                  <div class="form-field airport-field">
                    <label class="form-label" for="to-{c.id}-{li}">{$t('review.to')}</label>
                    <input id="to-{c.id}-{li}" class="form-input mono" class:target={isFocused(c.id, li, 'arrival_airport')} bind:value={leg.arrival_airport} maxlength="3" onfocus={() => (focused = { id: c.id, leg: li, field: 'arrival_airport' })} />
                    {#if doubts[c.id]?.[li]?.arrival_airport}<p class="doubt">{$t('review.ai_guess', { values: { value: doubts[c.id][li].arrival_airport } })}</p>{/if}
                  </div>
                </div>
                <div class="form-row">
                  <div class="form-field">
                    <label class="form-label" for="dep-{c.id}-{li}">{$t('review.departure')}</label>
                    <input id="dep-{c.id}-{li}" type="datetime-local" class="form-input" class:target={isFocused(c.id, li, 'departure_datetime')} bind:value={leg.departure_datetime} onfocus={() => (focused = { id: c.id, leg: li, field: 'departure_datetime' })} />
                    {#if doubts[c.id]?.[li]?.departure_datetime}<p class="doubt">{$t('review.ai_guess', { values: { value: doubts[c.id][li].departure_datetime } })}</p>{/if}
                  </div>
                  <div class="form-field">
                    <label class="form-label" for="arr-{c.id}-{li}">{$t('review.arrival')}</label>
                    <input id="arr-{c.id}-{li}" type="datetime-local" class="form-input" class:target={isFocused(c.id, li, 'arrival_datetime')} bind:value={leg.arrival_datetime} onfocus={() => (focused = { id: c.id, leg: li, field: 'arrival_datetime' })} />
                    {#if doubts[c.id]?.[li]?.arrival_datetime}<p class="doubt">{$t('review.ai_guess', { values: { value: doubts[c.id][li].arrival_datetime } })}</p>{/if}
                  </div>
                </div>
                {#if forms[c.id].length > 1}
                  <button type="button" class="btn btn-secondary btn-sm" onclick={() => removeLeg(c.id, li)}>{$t('review.remove_flight')}</button>
                {/if}
              </fieldset>
            {/each}
            <div class="form-row">
              <div class="form-field">
                <label class="form-label" for="ref-{c.id}">{$t('review.booking_ref')}</label>
                <input id="ref-{c.id}" class="form-input mono" value={forms[c.id][0]?.booking_reference ?? ''} oninput={(e) => forms[c.id].forEach((l) => (l.booking_reference = (e.currentTarget as HTMLInputElement).value))} />
              </div>
            </div>
            <div class="review-form-actions">
              <button type="button" class="btn btn-secondary btn-sm" onclick={() => forms[c.id].push(emptyLeg(forms[c.id][0]?.booking_reference ?? null))}>{$t('review.add_flight')}</button>
              <span class="spacer"></span>
              <button type="button" class="btn btn-secondary" disabled={busy[c.id] === 'import'} onclick={() => cancelForm(c.id)}>{$t('review.cancel')}</button>
              <button type="button" class="btn btn-primary" disabled={!!busy[c.id]} onclick={() => doImport(c)}>
                {busy[c.id] === 'import' ? $t('review.importing') : $t('review.import')}
              </button>
            </div>
          </div>
        {/if}

        <footer class="review-actions">
          {#if !forms[c.id]}
            <button type="button" class="btn btn-primary btn-sm" onclick={() => openForm(c)}>{$t('review.create')}</button>
          {/if}
          <!-- Shown even without an AI, disabled: it tells the reader the
               better path exists. The reason is spelled out under the intro,
               since a disabled button's tooltip never shows on a phone. -->
          <button
            type="button"
            class="btn btn-secondary btn-sm"
            disabled={!aiAvailable || !!busy[c.id]}
            title={aiAvailable ? undefined : $t('review.ai_unavailable')}
            onclick={() => fillWithAi(c)}>✨ {$t('review.ai')}</button
          >
          <span class="spacer"></span>
          <button type="button" class="btn-link" onclick={() => dismiss(c)}>{$t('review.dismiss')}</button>
          <button type="button" class="btn-link" onclick={() => ignoreSender(c)}>{$t('review.ignore_sender')}</button>
        </footer>
      </article>
    {/each}
  {/if}
</div>

<style>
  .review-page {
    max-width: 820px;
  }
  .review-intro {
    color: var(--text-secondary);
    font-size: 0.9rem;
    margin: 0 0 var(--space-md);
  }
  .review-ai-hint {
    margin: -8px 0 var(--space-md);
  }
  .review-head {
    margin-bottom: 12px;
  }
  .review-subject {
    font-size: 1.05rem;
    font-weight: 600;
    margin: 0 0 4px;
    overflow-wrap: anywhere;
  }
  .review-meta {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    color: var(--text-secondary);
    font-size: 0.82rem;
  }
  .review-sender {
    overflow-wrap: anywhere;
  }
  .review-label {
    font-size: 0.8rem;
    color: var(--text-secondary);
    margin-bottom: 6px;
  }
  .chip-groups {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .chip-group {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
  }
  .chip-group-label {
    font-size: 0.78rem;
    color: var(--text-secondary);
    min-width: 72px;
  }
  .chip {
    border: 1px solid var(--border-strong);
    background: var(--bg-subtle);
    color: var(--text-primary);
    border-radius: 999px;
    padding: 4px 10px;
    font-size: 0.82rem;
    cursor: pointer;
    min-height: 32px;
  }
  .chip:hover {
    border-color: var(--accent);
  }
  .review-excerpt {
    margin: 12px 0;
  }
  .review-excerpt summary {
    cursor: pointer;
  }
  .excerpt-lines {
    border-left: 2px solid var(--border-strong);
    padding: 4px 0 4px 10px;
    font-size: 0.82rem;
    color: var(--text-secondary);
    display: flex;
    flex-direction: column;
    gap: 3px;
  }
  .excerpt-line {
    overflow-wrap: anywhere;
  }
  .excerpt-line :global(mark) {
    background: color-mix(in srgb, var(--warning) 30%, transparent);
    color: var(--text-primary);
    border-radius: 3px;
    padding: 0 2px;
  }
  .review-note {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .review-form {
    margin-top: 12px;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .structured-review {
    margin: 14px 0;
    padding: 14px;
    border: 1px solid var(--border);
    border-radius: var(--radius-lg);
    background: var(--bg-subtle);
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .structured-disclosure,
  .parser-sample-optin {
    margin: 0;
    color: var(--text-secondary);
    font-size: 0.85rem;
  }
  .structured-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }
  .structured-head h3 {
    margin: 0;
    font-size: 1rem;
  }
  .reservation-card {
    min-width: 0;
    border: 1px solid var(--border);
    border-radius: var(--radius-md);
    background: var(--bg-card);
    padding: 10px 12px;
    margin: 0;
  }
  .reservation-card legend {
    font-weight: 600;
  }
  .reservation-card legend label,
  .parser-sample-optin {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .reservation-field {
    display: flex;
    flex: 1;
    flex-direction: column;
    gap: 4px;
    min-width: 0;
    font-size: 0.8rem;
    color: var(--text-secondary);
  }
  .structured-warnings {
    color: var(--warning, #b45309);
    margin: 0;
    padding-left: 20px;
    font-size: 0.88rem;
  }
  .trip-target {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .review-leg {
    border: 1px solid var(--border);
    border-radius: var(--radius-lg);
    padding: 10px 12px;
    margin: 0;
  }
  .review-leg legend {
    font-size: 0.8rem;
    color: var(--text-secondary);
    padding: 0 4px;
  }
  .airport-field {
    max-width: 120px;
  }
  .doubt {
    margin: 4px 0 0;
    font-size: 0.78rem;
    color: var(--warning-text);
  }
  .form-input.target {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }
  .review-form-actions,
  .review-actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
  }
  .review-actions {
    margin-top: 12px;
    padding-top: 12px;
    border-top: 1px solid var(--border);
  }
  .spacer {
    flex: 1;
  }
  .btn-link {
    background: none;
    border: none;
    color: var(--text-secondary);
    font-size: 0.85rem;
    cursor: pointer;
    padding: 6px 4px;
    min-height: 36px;
  }
  .btn-link:hover {
    color: var(--text-primary);
    text-decoration: underline;
  }
  @media (max-width: 560px) {
    .airport-field {
      max-width: none;
    }
    .chip-group-label {
      min-width: 100%;
    }
  }
</style>
