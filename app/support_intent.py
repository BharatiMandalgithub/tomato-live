"""Tiny, offline supervised intent model for the two supported support tasks.

Multinomial Naive Bayes trained at import on labeled support utterances.
It selects a read-only tool, never generates order data. Unknown requests
default to order lookup rather than producing an invented answer.
"""
from collections import Counter
from math import log
import re

EXAMPLES = {
    "fetch_order": (
        "where is my order", "where is my food now", "track my delivery",
        "show the current status", "has the rider picked up my food",
        "when will my meal arrive", "what is the estimated arrival time",
        "how many minutes until delivery", "where is the courier",
        "give me my order status", "is my order ready", "check my delivery",
        "what is happening with my food", "which rider is assigned",
        "can i see the rider location", "tell me when my food will arrive",
    ),
    "classify_delay": (
        "why is my order late", "why is delivery delayed", "what is causing the delay",
        "why is this taking so long", "why hasn't my food arrived",
        "what is holding up my order", "why is the rider so slow",
        "the delivery missed its promised time", "my food is overdue",
        "why is the restaurant taking forever", "explain the wait",
        "what caused the hold up", "my delivery is running behind",
        "why has my meal not been delivered", "give the reason for lateness",
        "what is blocking the delivery",
    ),
}


def features(question):
    words = re.findall(r"[a-z]+", question.lower())
    return words + [a+" "+b for a,b in zip(words,words[1:])]


COUNTS = {label:Counter(f for example in examples for f in features(example))
          for label,examples in EXAMPLES.items()}
VOCABULARY = set().union(*(counts.keys() for counts in COUNTS.values()))
TOTALS = {label:sum(counts.values()) for label,counts in COUNTS.items()}


def select_intent(question):
    observed = [f for f in features(question) if f in VOCABULARY]
    if not observed:
        return "fetch_order"
    # Equal class priors, Laplace-smoothed likelihoods.
    scores = {label:sum(log((counts[f]+1)/(TOTALS[label]+len(VOCABULARY)))
                        for f in observed) for label,counts in COUNTS.items()}
    return max(scores, key=scores.get)
