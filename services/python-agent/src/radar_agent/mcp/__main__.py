"""Allow running `python -m radar_agent.mcp` directly as an MCP stdio server."""
from radar_agent.mcp.server import main

if __name__ == "__main__":
    main()
