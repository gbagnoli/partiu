/**
 * Failure handling for a trip card's cover image.
 *
 * A failed card cover shows its fallback glyph. The error handler does not
 * mutate the cover: it may be a user uploaded image with a transient failure.
 *
 * Manual refresh is not here: that control lives inside the trip, where the
 * image is large enough to judge. On a card it covered a third of the photo.
 *
 * Usage:
 *   const imgRefresh = new ImageRefreshManager();
 *   // in template: imgFailed={imgRefresh.imgFailed[trip.id] ?? false}
 *                  onImageError={(e) => imgRefresh.handleError(e, trip.id)}
 */

export class ImageRefreshManager {
  imgFailed = $state<Record<string, boolean>>({});
  handleError(_e: Event, tripId: string) {
    // A stored custom cover may fail temporarily. Never replace it as a side
    // effect of an image error; only the user can request a random refresh.
    this.imgFailed = { ...this.imgFailed, [tripId]: true };
  }
}
