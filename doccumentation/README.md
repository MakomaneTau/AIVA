# AIVA Milestone 1 documentation

This package documents `MakomaneTau/AIVA` at `development` commit [`6357385b391507375a3059e5302d58823ab5afd4`](https://github.com/MakomaneTau/AIVA/commit/6357385b391507375a3059e5302d58823ab5afd4).

The `doccumentation/` directory at the root of the AIVA repository contains the editable Markdown in `content/`, the design assets in `assets/`, the generator in `tools/`, and the generated site in `site/`.

## Open the site

From the repository root or the extracted ZIP, open `doccumentation/site/index.html` in a browser. The site, navigation and search work offline. GitHub and provider links require internet access. For a local HTTP preview, run this command from inside `doccumentation/` and visit `http://127.0.0.1:8080/`.

```text
python -m http.server 8080 --bind 127.0.0.1 --directory site
```

## Edit and rebuild

From inside `doccumentation/`, update the Markdown in `content/` and static files in `assets/`, then regenerate `site/`. The page catalogue and source snapshot are defined in `tools/build_site.py`. Commit the edits and rebuilt site in `development`.

```text
python -m pip install -r requirements-docs.txt
python tools/build_site.py
```

## Publish on GitHub Pages

GitHub Pages serves the root of `gh-pages`. To publish an update, sync the contents of `doccumentation/site/` to that branch’s root, including `.nojekyll` and `assets/`. Commit and push the branch, then check the Pages deployment and open the site. [Live Milestone 1 site](https://makomanetau.github.io/AIVA/) · [Repository Pages settings](https://github.com/MakomaneTau/AIVA/settings/pages) · [GitHub publishing-source documentation](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site).
