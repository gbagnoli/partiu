<script lang="ts">
  import { onMount, tick } from 'svelte';
  import { tripsApi, type TripImageSearchResult } from '../api/client';
  import { tripImageBust } from '../lib/tripImageStore';
  import { t } from '../lib/i18n';

  let { tripId, onSelected }: { tripId: string; onSelected?: (credit: { photographer: string; photographer_url: string; source_url: string } | null) => void } = $props();
  let open = $state(false);
  let query = $state('');
  let results = $state<TripImageSearchResult[]>([]);
  let nextPage = $state<number | null>(null);
  let activeQuery = $state('');
  let provider = $state<'unsplash' | 'commons'>('unsplash');
  let busy = $state(false);
  let error = $state('');
  let hasSearched = $state(false);
  let searchFailed = $state(false);
  let trigger: HTMLButtonElement;
  let queryInput = $state<HTMLInputElement>();

  onMount(() => {
    const handleKeydown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && open) {
        event.preventDefault();
        void closePicker();
      }
    };
    window.addEventListener('keydown', handleKeydown);
    return () => window.removeEventListener('keydown', handleKeydown);
  });

  async function showPicker() {
    open = true;
    await tick();
    queryInput?.focus();
  }

  async function closePicker() {
    open = false;
    await tick();
    trigger?.focus();
  }


  async function upload(event: Event) {
    const input = event.currentTarget as HTMLInputElement;
    const file = input.files?.[0];
    if (!file) return;
    error = '';
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type) || file.size > 10 * 1024 * 1024) {
      error = $t('trip_image.invalid_file');
      input.value = '';
      return;
    }
    busy = true;
    try {
      await tripsApi.uploadTripImage(tripId, file);
      onSelected?.(null);
      tripImageBust.bust(tripId);
      await closePicker();
    } catch { error = $t('trip_image.failed'); }
    finally { busy = false; input.value = ''; }
  }

  async function search(page = 1, append = false) {
    const term = append ? activeQuery : query.trim();
    if (!term || busy) return;
    busy = true;
    error = '';
    if (!append) {
      results = [];
      nextPage = null;
      activeQuery = term;
      searchFailed = false;
      hasSearched = true;
    }
    try {
      const response = await tripsApi.searchTripImages(tripId, term, page);
      const seen = new Set(results.map(resultKey));
      const newItems = response.items.filter(item => {
        const key = resultKey(item);
        if (seen.has(key)) return false;
        seen.add(key);
        return true;
      });
      results = append ? [...results, ...newItems] : newItems;
      nextPage = response.next_page;
      provider = response.provider;
    }
    catch {
      searchFailed = true;
      error = $t('trip_image.search_failed');
    }
    finally { busy = false; }
  }

  async function loadMore() {
    if (!nextPage || busy || !activeQuery) return;
    await search(nextPage, true);
  }

  function resultKey(item: TripImageSearchResult) {
    return item.photo_id ? `u:${item.photo_id}` : `c:${item.page_id}`;
  }

  async function choose(item: TripImageSearchResult) {
    busy = true;
    error = '';
    try {
      const selection = item.photo_id ? { photo_id: item.photo_id } : { page_id: item.page_id! };
      const credit = await tripsApi.selectTripImage(tripId, selection);
      onSelected?.(credit);
      tripImageBust.bust(tripId);
      await closePicker();
    } catch { error = $t('trip_image.failed'); }
    finally { busy = false; }
  }
</script>

<div class="trip-image-picker">
  <button bind:this={trigger} class="picker-trigger" type="button" aria-expanded={open} aria-controls="trip-image-picker-panel" onclick={() => open ? closePicker() : showPicker()}>
    {$t('trip_image.change')}
  </button>
  {#if open}
    <div id="trip-image-picker-panel" class="picker-panel" role="region" aria-label={$t('trip_image.title')}>
      <header><strong>{$t('trip_image.title')}</strong><button type="button" class="close" aria-label={$t('common.close')} onclick={closePicker}>×</button></header>
      <label class="upload-label">{$t('trip_image.upload')}
        <input aria-label={$t('trip_image.upload')} type="file" accept="image/jpeg,image/png,image/webp" onchange={upload} disabled={busy} />
      </label>
      <p class="hint upload-hint">{$t('trip_image.upload_hint')}</p>
      <p class="hint">{$t('trip_image.license_hint')}</p>
      <form onsubmit={(e) => { e.preventDefault(); search(); }}>
        <label for="trip-image-query">{$t('trip_image.search_label')}</label>
        <div class="search-row"><input bind:this={queryInput} id="trip-image-query" bind:value={query} placeholder={$t('trip_image.search_placeholder')} /><button class="btn btn-secondary" type="submit" disabled={busy || !query.trim()}>{$t('trip_image.search')}</button></div>
      </form>
      {#if busy}<p role="status">{$t('common.loading')}</p>{/if}
      {#if error}<p class="error" role="alert">{error}</p>{/if}
      {#if results.length}
        <p class="provider-label">{$t(provider === 'unsplash' ? 'trip_image.provider_unsplash' : 'trip_image.provider_commons')}</p>
        <div class="results" aria-label={$t('trip_image.results')}>
          {#each results as item (resultKey(item))}
            <div class="result">
              <img src={item.thumbnail_url} alt="" loading="lazy" />
              <span class="result-title">{item.title}</span>
              <span class="credit">{#if item.photographer}<a href={item.photographer_url} target="_blank" rel="noopener noreferrer">{item.photographer}</a> · {/if}{item.license} · <a href={item.source_url} target="_blank" rel="noopener noreferrer">{$t('trip_image.source')}</a></span>
              <button type="button" class="btn btn-secondary choose" disabled={busy} onclick={() => choose(item)}>{$t('trip_image.choose')}</button>
            </div>
          {/each}
        </div>
      {:else if hasSearched && !busy && !searchFailed}
        <p class="hint">{$t('trip_image.no_results')}</p>
      {/if}
      {#if nextPage}<button type="button" class="btn btn-secondary more" disabled={busy} onclick={loadMore}>{$t('trip_image.more')}</button>{/if}
    </div>
  {/if}
</div>

<style>
  .trip-image-picker { width: 100%; margin: var(--space-sm, .5rem) 0; }
  .picker-trigger { border: 0; border-radius: 999px; padding: .48rem .8rem; color: white; background: #182332d9; cursor: pointer; font: inherit; }
  .picker-trigger:hover { background: #182332; }
  .picker-panel { width: 100%; margin-top: .65rem; padding: 1rem; border: 1px solid var(--border, #d8dee8); border-radius: .8rem; background: var(--bg-card, white); color: var(--text-primary, #182332); }
  header { display: flex; justify-content: space-between; align-items: center; margin-bottom: .75rem; }
  .close { border: 0; background: none; font-size: 1.4rem; cursor: pointer; color: inherit; }
  .upload-label { display: grid; gap: .35rem; font-weight: 600; }
  input { max-width: 100%; }
  .hint { margin: .45rem 0 .85rem; color: var(--text-muted, #687386); font-size: .85rem; }
  form { display: grid; gap: .35rem; }
  .search-row { display: flex; gap: .4rem; }
  .search-row input { min-width: 0; flex: 1; }
  .results { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .5rem; margin-top: .75rem; max-height: min(24rem, 55vh); overflow-y: auto; overscroll-behavior: contain; }
  .result { min-width: 0; padding: .35rem; border: 1px solid var(--border, #d8dee8); border-radius: .5rem; background: transparent; color: inherit; }
  .result:hover { border-color: var(--primary, #4778d0); }
  .result img { display: block; width: 100%; height: 6rem; object-fit: cover; border-radius: .3rem; }
  .result-title, .credit { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; margin-top: .25rem; }
  .result-title { font-size: .85rem; }
  .credit { font-size: .72rem; color: var(--text-muted, #687386); }
  .error { color: var(--danger, #b42318); }
  .choose { width: 100%; margin-top: .35rem; }
  .more { width: 100%; margin-top: .55rem; }
  .provider-label { margin: .55rem 0 0; font-size: .75rem; color: var(--text-muted, #687386); }
  @media (max-width: 520px) { .results { grid-template-columns: 1fr; max-height: 19rem; } }
</style>
