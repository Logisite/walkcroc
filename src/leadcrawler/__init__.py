"""leadcrawler — exhaustive email-yielding crawler + intel graph.

Layered package:
  core    config + pydantic boundary models
  fetch   robots / httpx fetcher / sitemap discovery
  parse   BeautifulSoup extraction + email classification
  store   SQLite frontier (resume) + graph store
  intel   GitHub / registries / DNS / HN / archives / graphwalk / seeds
  engine  domain-parallel BFS driving all of the above
  cli     argparse front end (continuous mode, signals, STOP file)
"""
__version__ = "1.0.0"
