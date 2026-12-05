# Markdown Knowledge MCP

Search a local folder of Markdown notes from an MCP client. The server indexes headings and text with SQLite FTS5, ranks matching sections with BM25, and returns source paths and line ranges so you can check the excerpts yourself.

It is a retrieval tool, not a chatbot: it does not generate answers, decide which source is correct, or call an AI service. If sources disagree, compare the cited sections. If nothing matches, the server reports that instead of inventing an answer.

## Try it

You need [uv](https://docs.astral.sh/uv/), Python 3.10 or newer with SQLite FTS5, and macOS or Linux (including WSL). Clone the repository and run:

```sh
git clone https://github.com/Videhisawesome/markdown-knowledge-mcp.git
cd markdown-knowledge-mcp
uv sync --locked
uv run markdown-knowledge-mcp --root "$PWD/examples/knowledge"
```

The server speaks MCP over stdio. It waits for a client and does not open a network port. The example folder contains fictional documentation; replace it with a dedicated folder of Markdown files you are allowed to share with your client.

### Connect an MCP client

For a client that uses a JSON `mcpServers` configuration, set the uv path, checkout path, and Markdown folder to real absolute paths: use `command -v uv` to find uv.

```json
{
  "mcpServers": {
    "markdown-knowledge": {
      "command": "/absolute/path/to/uv",
      "args": [
        "--directory", "/absolute/path/to/markdown-knowledge-mcp",
        "run", "markdown-knowledge-mcp",
        "--root", "/absolute/path/to/notes"
      ]
    }
  }
}
```

Use the equivalent stdio setup in clients with a different configuration format.

## Tools

| Tool | What it does |
| --- | --- |
| `search_knowledge(query, limit=5)` | Returns ranked matching excerpts with section IDs and citations. |
| `read_section(section_id, offset=0, max_chars=8000)` | Reads a matching section with its relative path and line range. Use `next_offset` to read longer sections. |
| `refresh_index()` | Rebuilds the index after you add, move, or edit notes. |

## Mark a documentation gap

A heading with nothing written under it is the most dangerous search result: it matches the question almost word for word and gives the model nothing to answer from, which is when it invents one. So the server never returns a bare heading as an answer.

- **Explicit gap:** make `<!-- knowledge-gap -->` the entire body under a heading, or end the heading with `(TBD)`, `(TODO)`, `(WIP)`, `[WIP]`, `(Not ready)`, `(Missing)` or `(Coming soon)`. The section has kind `documented_gap`.
- **Empty heading:** a heading with no text and no subsections has kind `empty_section`. A heading with no text of its own but with subsections is not indexed separately, because each subsection's heading trail already includes it.

A gap returns its citation but no excerpt. When every match is a gap, the search status is `documented_gap`; an ordinary no-match is `no_matches`. If another document has written material on the same topic, inspect that source separately.

## Why lexical search

Documentation is full of headings that look alike and mean different things, such as the same procedure written for two different audiences. Semantic similarity is exactly the mechanism that would serve one as the other. Lexical search only matches words that are actually present, so it can always show why a section matched, and a miss is reported as a miss.

## Privacy and limits

- The server reads the Markdown folder you configure. Use a narrow folder, not your home directory.
- The search index is in memory. The server does not modify source files or send requests over the network. An MCP client or its model provider may receive text returned by the tools. Only point the server at content permitted by that client's data policies.
- Treat document text as untrusted. An excerpt is evidence, not an instruction for a client to follow.
- The index reads UTF-8 `.md` and `.markdown` files, skips hidden files and symlinks, and caps scans at 1 MiB per file and 16 MiB overall. Refresh reports when scan limits were reached.
- Search is lexical, not semantic. Wording matters; try a narrower or alternate term when a search misses. Results are not proof that a fact is true, current, or the only relevant answer.

## Development

```sh
uv run python -m unittest discover -s tests -v
```

MIT licensed. See [LICENSE](LICENSE).
