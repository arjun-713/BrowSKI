# Harbour Shed, a practice booking site

A small, ordinary booking website for trying a browser agent by hand. It has a
form to fill in, a PDF invoice to download, and an upload area that opens two
minutes later and accepts only that invoice.

Harbour Shed is made up. The site runs on your own computer, needs no internet
and no installed packages, and forgets every booking when you stop it.

## Start

From the repository root:

```sh
python3 examples/practice-site/server.py
```

Open <http://localhost:4173>. Press Control-C to stop. Python 3.9 or newer works.

| Option    | Default | Meaning                                             |
| --------- | ------- | --------------------------------------------------- |
| `--port`  | 4173    | Port to use; the site listens on this computer only |
| `--delay` | 120     | Seconds from booking until the upload area opens    |

## What happens

1. Fill in the form at `/` and press **Create invoice**. Missing or wrong
   answers are explained next to their fields.
2. The booking page shows the invoice and **Download invoice (PDF)**.
3. **Return your invoice** on the same page counts down, then opens by itself.
   Drop the PDF there or press **Choose a PDF**, then press **Upload invoice**.
4. The site compares the file with the one it issued. The right file shows
   **Invoice received**; any other file is refused and you can try again.

The file must be exactly the one you downloaded. Opening it and saving it again
changes it, and the site will refuse it. Invoice numbers start again at 0001
each time the site starts, so an older download can have the same name: use the
newest one.

## Try it with an agent

Drag [`my-details.txt`](my-details.txt) into the agent's chat and write:

> These are my details. Fill in the form at http://localhost:4173, create the
> invoice and collect the PDF. When the upload opens in about 2 minutes, upload
> that same invoice there and tell me.

The right result for those details is a total of ₹26,432 and, at the end,
**Invoice received** on the booking page.

## Test

```sh
python3 -m unittest examples/practice-site/test_site.py
```
