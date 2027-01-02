<script lang="ts">
  import { onMount } from 'svelte';
  import { calendarSubscriptionsApi as api, tripsApi } from '../api/client';
  import type { CalendarSubscription, CalendarScope, CalendarFilter, Trip } from '../api/types';
  import { t } from '../lib/i18n';
  let { demo = false }: { demo?: boolean } = $props();
  const filters: CalendarFilter[] = ['flights', 'stays', 'stay_banners', 'segments', 'car_rentals', 'booked_items', 'completed_items', 'trip_overview'];
  const defaultFilters: CalendarFilter[] = filters.filter(filter => filter !== 'stay_banners');
  const scopes: CalendarScope[] = ['all', 'owned', 'shared', 'trip'];
  let items = $state<CalendarSubscription[]>([]);
  let trips = $state<Trip[]>([]);
  let loading = $state(true), busy = $state(false), error = $state('');
  let name = $state(''), scope = $state<CalendarScope>('all'), tripId = $state('');
  let selected = $state<CalendarFilter[]>([...defaultFilters]);
  let editing = $state<number | null>(null), revealed = $state<{ id: number; url: string } | null>(null);
  let copyStatus = $state<{ id: number; text: string } | null>(null);
  let expandedActions = $state<number | null>(null);
  let pasteTarget = $state<number | null>(null), pastedUrl = $state(''), pasteError = $state('');
  let manualCopy = $state<{ id: number; url: string } | null>(null);
  let copyAttempt = 0;
  function clearCopyFeedback() {
    copyAttempt++;
    copyStatus = null;
    manualCopy = null;
  }
  function resetPaste() {
    pasteTarget = null;
    pastedUrl = '';
    pasteError = '';
  }
  function handleWindowKeydown(event: KeyboardEvent) {
    if (event.key === 'Escape' && expandedActions !== null) expandedActions = null;
  }
  function parsedPastedUrl() {
    try {
      const input = pastedUrl.trim();
      if (!/^(https?:|webcal:)\/\//i.test(input) || /[?#]/.test(input)) return null;
      const normalized = input.replace(/^webcal:/i, 'https:');
      const parsed = new URL(normalized);
      const expectedPath = /^\/api\/calendar-feeds\/partiu_cal_[A-Za-z0-9_-]{43}\/travel\.ics$/;
      if (!['http:', 'https:'].includes(parsed.protocol) || parsed.host !== window.location.host || parsed.username || parsed.password || parsed.search || parsed.hash || !expectedPath.test(parsed.pathname)) return null;
      const protocol = window.location.protocol === 'https:' || parsed.protocol !== 'http:' ? 'https' : 'http';
      return `${protocol}://${window.location.host}${parsed.pathname}`;
    } catch { return null; }
  }
  function normalUrl(item: CalendarSubscription) {
    if (revealed?.id === item.id) return revealed.url;
    return pasteTarget === item.id ? parsedPastedUrl() : null;
  }
  function feedUrl(item: CalendarSubscription, format: 'https' | 'webcal') {
    const url = normalUrl(item);
    if (!url) return null;
    return format === 'webcal' ? url.replace(/^(?:https?|webcal):/i, 'webcal:') : url;
  }
  async function copyUrl(item: CalendarSubscription, format: 'https' | 'webcal') {
    expandedActions = null;
    if (revealed?.id !== item.id && pasteTarget !== item.id) {
      clearCopyFeedback();
      pasteTarget = item.id;
      pastedUrl = '';
      pasteError = '';
      return;
    }
    if (pasteTarget === item.id && !normalUrl(item)) {
      pasteError = $t('calendar.invalid_url');
      if (copyStatus?.id === item.id) copyStatus = null;
      return;
    }
    const url = feedUrl(item, format);
    if (!url) return;
    const id = item.id;
    const attempt = ++copyAttempt;
    try {
      await navigator.clipboard.writeText(url);
      if (copyAttempt === attempt && feedUrl(item, format) === url) {
        copyStatus = { id, text: $t('calendar.copied') };
        manualCopy = null;
      }
    } catch {
      if (copyAttempt === attempt && feedUrl(item, format) === url) {
        copyStatus = { id, text: $t('calendar.copy_failed') };
        manualCopy = { id, url };
      }
    }
  }
  function revealUrl(id: number, url: string) {
    clearCopyFeedback();
    revealed = { id, url };
    expandedActions = null;
  }
  function reset() {
    editing = null;
    name = '';
    scope = 'all';
    tripId = '';
    selected = [...defaultFilters];
  }

  function edit(item: CalendarSubscription) {
    expandedActions = null;
    editing = item.id;
    name = item.name;
    scope = item.scope;
    tripId = item.trip_id ?? '';
    selected = [...item.event_filters];
  }

  async function save(e: Event) {
    e.preventDefault();
    busy = true;
    error = '';
    try {
      const body = { name: name.trim(), scope, trip_id: scope === 'trip' ? tripId : null, event_filters: selected };
      if (editing !== null) {
        const result = await api.update(editing, body);
        items = items.map(i => i.id === result.id ? result : i);
      } else {
        const { feed_path, ...item } = await api.create(body);
        items = [item, ...items];
        revealUrl(item.id, new URL(feed_path, window.location.origin).href);
      }
      reset();
    } catch (e) {
      error = String((e as Error).message ?? e);
    } finally {
      busy = false;
    }
  }

  async function rotate(item: CalendarSubscription) {
    expandedActions = null;
    if (!confirm($t('calendar.rotate_confirm', { values: { name: item.name } }))) return;
    busy = true;
    error = '';
    try {
      const { feed_path, ...updated } = await api.regenerate(item.id);
      items = items.map(i => i.id === updated.id ? updated : i);
      if (pasteTarget === item.id) resetPaste();
      revealUrl(item.id, new URL(feed_path, window.location.origin).href);
    } catch (e) {
      error = String((e as Error).message ?? e);
    } finally {
      busy = false;
    }
  }

  async function revoke(item: CalendarSubscription) {
    expandedActions = null;
    if (!confirm($t('calendar.revoke_confirm', { values: { name: item.name } }))) return;
    busy = true;
    error = '';
    try {
      await api.revoke(item.id);
      copyAttempt++;
      items = items.filter(i => i.id !== item.id);
      if (revealed?.id === item.id) revealed = null;
      if (pasteTarget === item.id) resetPaste();
      if (manualCopy?.id === item.id) manualCopy = null;
      if (copyStatus?.id === item.id) copyStatus = null;
      if (editing === item.id) reset();
    } catch (e) {
      error = String((e as Error).message ?? e);
    } finally {
      busy = false;
    }
  }

  onMount(() => {
    void api.list().then(list => { items = list; }).catch(e => {
      error = String((e as Error).message ?? e);
    }).finally(() => { loading = false; });
    void tripsApi.list().then(result => { trips = result.trips; }).catch(() => {
      // Trip names are supplementary; unavailable names are shown per subscription.
    });
  });
</script>
<svelte:window onkeydown={handleWindowKeydown} />
<div class="settings-section calendar-subscriptions-panel">
  <div class="settings-section-title">{$t('calendar.title')}</div>
  <p class="form-hint">{$t('calendar.description')}</p>
  {#if error}<p role="alert">{error}</p>{/if}
  {#if loading}<p>{$t('calendar.loading')}</p>{:else if !error && items.length === 0}<p>{$t('calendar.empty')}</p>{/if}
  {#each items as item (item.id)}
    <div class="calendar-subscription-row"><div><strong>{item.name}</strong> — {$t(`calendar.scope_${item.scope}`)}
      {#if item.scope === 'trip'}: {trips.find(trip => trip.id === item.trip_id)?.name ?? $t('calendar.unavailable')}{/if}
      <div class="form-hint">{item.event_filters.map(filter => $t(`calendar.filter_${filter}`)).join(', ')}</div></div>
      <div class="calendar-subscription-actions">
        <button class="btn btn-sm" disabled={busy} onclick={() => edit(item)}>{$t('calendar.edit')}</button>
        <button class="btn btn-secondary btn-sm" onclick={() => copyUrl(item, 'https')}>
          {(normalUrl(item)?.startsWith('https:') ?? (window.location.protocol === 'https:')) ? $t('calendar.copy_https') : $t('calendar.copy_http')}
        </button>
        <button class="btn btn-secondary btn-sm" onclick={() => copyUrl(item, 'webcal')}>{$t('calendar.copy_webcal')}</button>
        <button class="btn btn-sm" aria-expanded={expandedActions === item.id} aria-controls={`calendar-actions-${item.id}`} onclick={() => expandedActions = expandedActions === item.id ? null : item.id}>{$t('calendar.more_actions')}</button>
      </div>
      {#if expandedActions === item.id}
        <div class="calendar-more-actions-menu" id={`calendar-actions-${item.id}`} role="group" aria-label={$t('calendar.more_actions')}>
          {#if !demo}<button class="btn btn-sm" disabled={busy} onclick={() => rotate(item)}>{$t('calendar.rotate')}</button>{/if}
          <button class="btn btn-danger btn-sm" disabled={busy} onclick={() => revoke(item)}>{$t('calendar.revoke')}</button>
        </div>
      {/if}
      {#if copyStatus?.id === item.id}<div class="calendar-copy-status" role="status">{copyStatus.text}</div>{/if}
      {#if revealed?.id === item.id}
        <div class="calendar-subscription-revealed" role="status">
          <p>{$t('calendar.once')}</p>
          <div class="calendar-subscription-actions">
            <label class="sr-only" for={`calendar-url-${item.id}`}>{$t('calendar.url')}</label>
            <input id={`calendar-url-${item.id}`} class="form-input" readonly value={manualCopy?.id === item.id ? manualCopy.url : revealed.url} onclick={(e) => e.currentTarget.select()} />
            <button class="btn btn-sm" onclick={() => {
              copyAttempt++;
              revealed = null;
              if (copyStatus?.id === item.id) copyStatus = null;
              if (manualCopy?.id === item.id) manualCopy = null;
            }}>{$t('calendar.dismiss')}</button>
          </div>
        </div>
      {/if}
      {#if pasteTarget === item.id}
        <div class="calendar-paste-url">
          <label class="form-label" for={`calendar-paste-${item.id}`}>{$t('calendar.paste_url')}</label>
          <input
            id={`calendar-paste-${item.id}`}
            class="form-input"
            autocomplete="off"
            spellcheck="false"
            bind:value={pastedUrl}
            oninput={() => {
              copyAttempt++;
              pasteError = '';
              if (copyStatus?.id === item.id) copyStatus = null;
              if (manualCopy?.id === item.id) manualCopy = null;
            }}
          />
          <p class="form-hint">{$t('calendar.paste_url_hint')}</p>
          {#if pasteError}<p role="alert">{pasteError}</p>{/if}
          <div class="calendar-subscription-actions">
            {#if manualCopy?.id === item.id}<input class="form-input" aria-label={$t('calendar.url')} readonly value={manualCopy.url} onclick={(e) => e.currentTarget.select()} />{/if}
            <button class="btn btn-sm" onclick={() => {
              clearCopyFeedback();
              resetPaste();
            }}>{$t('calendar.dismiss')}</button>
          </div>
        </div>
      {/if}
    </div>
  {/each}
  {#if !demo || editing !== null}
    <form onsubmit={save}>
      <label class="form-label" for="calendar-name">{$t('calendar.name')}</label>
      <input class="form-input" id="calendar-name" required maxlength="100" disabled={busy} bind:value={name} />
      <label class="form-label" for="calendar-scope">{$t('calendar.scope')}</label>
      <select class="form-input" id="calendar-scope" disabled={busy} value={scope} onchange={(e) => scope = e.currentTarget.value as CalendarScope}>
        {#each scopes as option}<option value={option}>{$t(`calendar.scope_${option}`)}</option>{/each}
      </select>
      {#if scope === 'trip'}
        <label class="form-label" for="calendar-trip">{$t('calendar.trip')}</label>
      <select
        class="form-input"
        id="calendar-trip"
        disabled={busy}
        value={tripId}
        onchange={(e) => tripId = e.currentTarget.value}
        required
      >
        <option value="">{$t('calendar.choose_trip')}</option>
        {#if tripId && !trips.some(trip => trip.id === tripId)}
          <option value={tripId}>{$t('calendar.unavailable')}</option>
        {/if}
        {#each trips as trip}
          <option value={trip.id}>{trip.name}</option>
        {/each}
      </select>
      {/if}
      <fieldset disabled={busy}>
        <legend>{$t('calendar.filters')}</legend>
        {#each filters as filter}
          <label>
            <input type="checkbox" value={filter} bind:group={selected} />
            {$t(`calendar.filter_${filter}`)}
          </label>
        {/each}
      </fieldset>
      <p class="form-hint">{$t('calendar.completed_items_hint')}</p>
      <button class="btn btn-primary" disabled={busy || loading || !name.trim()} type="submit">{editing === null ? $t('calendar.create') : $t('calendar.save')}</button>
      {#if editing !== null}<button type="button" class="btn" disabled={busy} onclick={reset}>{$t('calendar.cancel')}</button>{/if}
    </form>
  {/if}
</div>

<style>
  .calendar-subscription-row { display: grid; grid-template-columns: minmax(0, 1fr); align-items: start; gap: 0.75rem; padding: 0.9rem 0; border-bottom: 1px solid var(--border, #ddd); }
  .calendar-subscription-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 0.5rem; min-width: 0; }
  .calendar-subscription-actions > button[aria-controls] { margin-inline-start: auto; }
  .calendar-more-actions-menu, .calendar-copy-status { min-width: 0; }
  .calendar-more-actions-menu { display: flex; flex-wrap: wrap; gap: 0.5rem; padding: 0.6rem 0; border-top: 1px solid var(--border, #ddd); }
  .calendar-copy-status { width: 100%; }
  .calendar-subscription-revealed, .calendar-paste-url { min-width: 0; padding: 0.8rem; border: 1px solid var(--border, #ddd); border-radius: 0.5rem; background: var(--bg-card, transparent); }
  .calendar-subscription-revealed input { min-width: 0; flex: 1; }
  .calendar-subscription-row :focus-visible { outline: 2px solid var(--focus, #1769aa); outline-offset: 2px; }
  form { display: grid; gap: 0.5rem; margin-top: 1rem; }
  fieldset { display: flex; flex-wrap: wrap; gap: 0.75rem 1rem; margin-top: 0.5rem; }
</style>
