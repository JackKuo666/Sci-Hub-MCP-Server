# GitHub Copilot Integration Guide

This guide explains how to integrate the Sci-Hub MCP Server with GitHub Copilot in VS Code.

## Overview

The Sci-Hub MCP Server provides tools that allow GitHub Copilot to:
- Search for academic papers by DOI, title, or keywords
- Retrieve paper metadata
- Download PDFs from Sci-Hub

## Setup Instructions

### 1. Install Dependencies

First, create a virtual environment and install the required packages:

```bash
cd /path/to/Sci-Hub-MCP-Server
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Configure MCP Server

Create or edit `.vscode/mcp.json` in your VS Code workspace:

```json
{
  "servers": {
    "scihub": {
      "command": "/absolute/path/to/Sci-Hub-MCP-Server/.venv/bin/python",
      "args": [
        "/absolute/path/to/Sci-Hub-MCP-Server/copilot_mcp_server.py"
      ],
      "env": {}
    }
  }
}
```

**Important:** 
- Replace `/absolute/path/to/Sci-Hub-MCP-Server` with the actual absolute path
- On Windows, use forward slashes or escaped backslashes in paths
- Use the virtual environment's Python executable (`.venv/bin/python` or `.venv\Scripts\python.exe` on Windows)

### 3. Restart VS Code

After saving the configuration, restart VS Code or reload the window (Ctrl+Shift+P → "Developer: Reload Window").

## Available Tools

Once configured, Copilot will have access to the following tools:

1. **search_scihub_by_doi** - Search by Digital Object Identifier
2. **search_scihub_by_title** - Search by paper title
3. **search_scihub_by_keyword** - Search by keywords
4. **download_scihub_pdf** - Download paper PDFs
5. **get_paper_metadata** - Get metadata for a paper

## Example Usage

Ask Copilot questions like:

- "Search Sci-Hub for the paper with DOI 10.1038/nature09492"
- "Find papers about quantum computing on Sci-Hub"
- "Download the PDF for this paper to my Downloads folder"
- "Show me metadata for DOI 10.1126/science.1234567"

## Troubleshooting

### Server not starting

Check the Output panel in VS Code:
1. View → Output
2. Select "MCP Servers" from the dropdown
3. Look for error messages

Common issues:
- **Incorrect paths**: Verify all paths are absolute and correct
- **Missing dependencies**: Ensure `pip install -r requirements.txt` completed successfully
- **Python version**: Requires Python 3.10+

### Tools not appearing

1. Verify the MCP configuration is valid JSON
2. Check that the server appears in the MCP Servers output panel
3. Restart VS Code with a full quit and reopen

## Architecture

- **copilot_mcp_server.py**: Entry point for Copilot integration
- **sci_hub_server.py**: Main FastMCP server implementation
- **sci_hub_search.py**: Sci-Hub search and download logic

The server communicates with VS Code over stdio using the Model Context Protocol (MCP).

## Security Note

This tool is for research purposes only. Please respect copyright laws and use responsibly.
