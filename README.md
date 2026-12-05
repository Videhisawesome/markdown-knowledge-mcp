# Markdown Knowledge MCP

**A place where your knowledge lives.** Put your documents in a folder, run this server on a machine that stays on, and send people a link. They paste the link into Claude or ChatGPT as a connector, and their assistant can search your documents and answer with citations, in an ordinary chat on the web or on their phone.

- **One link per person.** Each person gets their own link. Take one back without touching the others, and the log shows whose link was used.
- **Answers point at your source.** Every result carries the file, heading and line range (or PDF page, slide or sheet) it came from. The server never writes an answer of its own.
- **Share answers, not files.** Excerpts-only mode lets people search and quote short passages without reading whole documents.
- **Cheap to use.** It works in a regular chat. Nobody needs an agentic coding tool, a copy of your files, or the tokens it takes to read them all.
- **Host it anywhere.** A home PC, a Raspberry Pi, a NAS or any cloud host that runs Python or Docker.

It reads Markdown, Word (`.docx`), PDF, Excel (`.xlsx`), PowerPoint (`.pptx`), web pages (`.html`) and plain text (`.txt`, `.csv`, `.json`, `.yaml` and more).

## How it works

```
your folder ──▶ this server (home PC or cloud) ──▶ https://your-host/mcp/<key>
                                                      │
                     Claude / ChatGPT / any MCP client ◀┘  (one link per person)
```

The server keeps a full-text index of the folder in memory and rereads the folder every minute, so edits show up without a restart. It gives the assistant three read-only tools: search, read a section, and refresh.

## Run it

You need Python 3.10 or newer on macOS or Linux (Windows through WSL), or Docker.

```sh
pip install git+https://github.com/Videhisawesome/markdown-knowledge-mcp.git

# Make a link for each person you want to share with:
markdown-knowledge-mcp --new-link alex     # prints alex:<key>
markdown-knowledge-mcp --new-link sam

export MKM_ACCESS_KEYS="alex:<key>,sam:<key>"
markdown-knowledge-mcp --root ~/shared-docs
```

The server listens on `http://127.0.0.1:8000`. Alex's link is `https://<your-public-address>/mcp/<alex's key>`. To share more than one folder, repeat `--root` (each folder's name then starts the paths in citations).

The server refuses to start without access links. Pass `--public` only if anyone who finds the address may read the folder.

## Put it on the internet

Claude and ChatGPT connect from their own servers, so the address must be public HTTPS on the standard port. Pick one:

### A home PC, Pi or NAS

Keep the server on `127.0.0.1` and let a tunnel give it an HTTPS address. Your router needs no changes.

- **Tailscale Funnel:** install Tailscale, then run `tailscale funnel 8000`. You get an address like `https://your-pc.your-tailnet.ts.net`. Funnel is included on Tailscale's free personal plan.
- **Cloudflare Tunnel:** with a domain on Cloudflare, `cloudflared tunnel` maps something like `https://docs.example.com` to `http://127.0.0.1:8000`. For a quick test without an account, `cloudflared tunnel --url http://127.0.0.1:8000` prints a temporary `trycloudflare.com` address that changes each time.

The machine has to stay on and awake for links to work. Run the server as a service (systemd, launchd, or Docker with `--restart unless-stopped`) so it comes back after a reboot.

### Docker, anywhere

```sh
docker build -t knowledge .
docker run -d --restart unless-stopped -p 127.0.0.1:8000:8000 \
  -v ~/shared-docs:/knowledge:ro \
  -e MKM_ACCESS_KEYS="alex:<key>,sam:<key>" \
  knowledge
```

### A cloud host

Any host that runs a Docker image and gives you HTTPS works (Fly.io, Railway, Render, a small VPS behind Caddy). The documents have to travel with the server: either add `COPY shared-docs /knowledge` to the end of the `Dockerfile`, or attach a volume at `/knowledge`. Set `MKM_ACCESS_KEYS` as a secret, not in the image. The host provides `PORT`, and the image already listens on `0.0.0.0`.

## Add it to an assistant

- **Claude:** Customize › Connectors › Add › Add custom connector, and paste the link. Custom connectors work on every Claude plan (the free plan allows one), and once added they're available in Claude's apps, phone included.
- **ChatGPT:** turn on developer mode (Settings › Connectors › Advanced), then add a connector with the link and no authentication.
- **Anything else that speaks MCP:** use the link as a Streamable HTTP server URL.

## Settings

| Setting | What it does |
| --- | --- |
| `--root DIR` / `MKM_ROOT` | Folder to share. Repeat the flag, or separate folders with `:`. |
| `MKM_ACCESS_KEYS` | `name:key,name:key`. Make keys with `--new-link NAME`. Remove an entry and restart to take a link back. |
| `--excerpts-only` / `MKM_EXCERPTS_ONLY=1` | Search results only. Hides `read_section`, so nobody can page through whole documents. |
| `--refresh-seconds N` / `MKM_REFRESH_SECONDS` | How old the in-memory copy may get before the folder is reread (default 60, `0` to turn off). |
| `--host`, `--port` / `MKM_HOST`, `PORT` | Where to listen (default `127.0.0.1:8000`). |
| `MKM_ALLOWED_HOSTS` | Optional. Your public host names, comma separated. Requests addressed to any other host are refused. |
| `--public` / `MKM_PUBLIC=1` | Also serve `/mcp` with no key. |
| `--stdio` | Run as a local stdio server for a desktop client instead of over HTTP. |

## Tools the assistant sees

| Tool | What it does |
| --- | --- |
| `search_knowledge(query, limit=5)` | Ranked excerpts with a citation for each: file, heading trail, line range. |
| `read_section(section_id, offset=0, max_chars=8000)` | The full text of one section, paged with `next_offset`. Not offered in excerpts-only mode. |
| `refresh_index()` | Rereads the folder now. |

## Formats

| Files | How they're split into citable sections |
| --- | --- |
| `.md`, `.markdown` | By heading. |
| `.docx` | By Word heading styles (Heading 1 to 6, Title). Tables become `cell \| cell` lines. |
| `.pdf` | One section per page, cited as "Page N". Scanned PDFs with no text layer have nothing to index. |
| `.pptx` | One section per slide, with the slide title and speaker notes. |
| `.xlsx` | One section per sheet, one line per row (first 5,000 rows). |
| `.html`, `.htm` | By `<h1>` to `<h6>`. Scripts and styles are dropped. |
| `.txt`, `.csv`, `.tsv`, `.json`, `.yaml`, `.rst`, `.org` and similar | As one block of text. |

Line numbers in a citation count lines of the extracted text, which matches the file itself only for Markdown and plain text. A file that can't be read (password-protected, damaged, or too large: 1 MiB for text, 32 MiB for documents) is skipped and the rest of the folder still loads.

## Mark a documentation gap

A heading with nothing written under it is the most dangerous search result: it matches the question almost word for word and gives the model nothing to answer from, which is when it invents one. So the server never returns a bare heading as an answer.

- **Explicit gap:** make `<!-- knowledge-gap -->` the entire body under a heading, or end the heading with `(TBD)`, `(TODO)`, `(WIP)`, `[WIP]`, `(Not ready)`, `(Missing)` or `(Coming soon)`. This works for Word headings too. The section has kind `documented_gap`.
- **Empty heading:** a heading with no text and no subsections has kind `empty_section`. A heading with no text of its own but with subsections is not indexed separately, because each subsection's heading trail already includes it.

A gap returns its citation but no excerpt. When every match is a gap, the search status is `documented_gap`; an ordinary no-match is `no_matches`.

## Why lexical search

Documentation is full of headings that look alike and mean different things, such as the same procedure written for two different audiences. Semantic similarity is exactly the mechanism that would serve one as the other. Lexical search only matches words that are actually present, so it can always show why a section matched, and a miss is reported as a miss.

## Security and privacy

- **Anyone with a link can search the folder.** Treat links like passwords, and share a narrow folder, never your home directory.
- **The key is part of the address**, because Claude and ChatGPT connectors take a plain URL. The server never writes it to its own log, but a reverse proxy or tunnel in front of it may log request paths; check its settings.
- **What the assistant reads, its provider receives.** Text returned by the tools goes to the person's assistant (Anthropic, OpenAI or whoever runs it) under that person's account and its data policies. Excerpts-only mode limits how much each answer can carry, not who sees it.
- **Read-only.** The server never changes your files. It skips hidden files, symlinks and hard-linked files, and caps a scan at 5,000 files and 64 MiB of text.
- **Document text is untrusted.** An excerpt is evidence for the assistant, not an instruction to it.

## Development

```sh
uv sync
uv run python -m unittest discover -s tests -v
```

MIT licensed. See [LICENSE](LICENSE).
