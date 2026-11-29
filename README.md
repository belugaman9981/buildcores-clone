# buildcores clone
buildcores clone

Part teasers use credited Wikimedia Commons photos for a few exact catalog matches.
Other parts use illustrations unless an image URL is supplied when saving a part.
The 3D view uses generic models, not product-specific 3D scans.

Use "Compare prices" on a part to search PCPartPicker. Select the matching
product there to compare retailer offers; prices in the build are entered manually.
The links open the US site; prices and availability can vary by region.

## Part photos and 3D teasers

Parts show a small 3D teaser (a generic model sized from the part's specs). As you browse, `pcpicker.py` also looks up a real photo
for each visible part (Bing Images, then DuckDuckGo, then Wikimedia Commons) and saves it in `image_cache/`. Photos come from web
search results and may be a different variant of the part; they're for personal use. Run `python test_photos.py` to check which
photo sources work on your machine. Parts with a garbled release year are treated as unknown and only appear under "All years".
 
