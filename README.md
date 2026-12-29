# Recall Check

Scan a product's barcode with your phone and check it against Government of Canada recalls.
Works in the browser on iPhone and Android. No app store, account or running cost.

## What the results mean

| Result | Meaning |
|---|---|
| **This barcode is in a recall** | The barcode is printed in a recall notice. Compare the dates and lot codes shown with your package: recalls often cover only some batches. |
| **This may be a recalled item** | The notice lists a related code, such as a shipping case, a misprinted barcode, or a store-weighed item. |
| **Similar products were recalled** | The barcode isn't listed, but the brand and product name look like a recalled item. |
| **No recall found** | Nothing matched. This is not proof of safety, because many notices list no barcode. |

Medicines and natural health products rarely have barcodes in their notices. Type the name or DIN/NPN instead.
Vehicles, medical devices and archived notices are not included.

## Try it on your phone now (same Wi-Fi)

```bash
python3 -m http.server 8765 --directory site
```

On your phone, open `http://YOUR-MAC-IP:8765` (System Settings > Wi-Fi > Details shows the IP address).
Browsers only allow live scanning on `https` sites, so this way you take a photo of the barcode instead.
Office networks and firewalls may block the connection.

## Put it online for shopping (GitHub Pages, free)

1. Create an empty **public** repository on your personal GitHub account.
2. Push the contents of this folder to its `main` branch. The commit email is public, so use GitHub's `noreply` address.
3. In the repository, open **Settings > Pages** and set **Source** to **GitHub Actions**.
4. Open **Actions > Update recalls and publish > Run workflow**. The address appears when it finishes.
5. Open that address on your phone. iPhone: **Share > Add to Home Screen**. Android: **menu > Add to Home screen**.

The workflow then refreshes the recall data every day.

## Files

- `build_index.py`: collects recalls and extracts barcodes. Run it to refresh the data by hand.
- `test_build_index.py`: tests for the barcode extraction.
- `site/`: the app. `match.js` holds the matching rules.
- `cache/`: recall pages already read, so refreshes are quick.

## Sources and privacy

- Recalls: [Government of Canada recalls and safety alerts](https://recalls-rappels.canada.ca/en). This tool is unofficial.
- Product names: [Open Food Facts](https://world.openfoodfacts.org). It receives a barcode number only when that barcode is not in a recall.
- Barcode reader: the open-source `barcode-detector` library, loaded from jsDelivr when the phone has no built-in reader.
- Recent scans stay on your phone.
