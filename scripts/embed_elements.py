"""Add passage meaning vectors to an existing collection: local embeddings only, no re-reading of documents."""
import argparse
import json
from kb.config import get_settings
from kb.embed import get_embedder
from kb.ingest.enrich import add_element_vectors


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--collection',required=True)
    args=parser.parse_args()
    settings=get_settings()
    print(json.dumps(add_element_vectors(args.collection,settings,get_embedder(settings)),indent=2))


if __name__=='__main__':main()
