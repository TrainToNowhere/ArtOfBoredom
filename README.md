# Maybe these are simply experiments with AI, exploring possibilities. Maybe they are a mirror.

Let’s jump down into the rabbit hole and see what we can pull out from the depths :)

## Experiments

Each experiment grew out of one question, in this order.

### 1. Universe

**Question:** How would an agent behave if it were given maximum freedom?

The agent, Bob, lives in a computer environment with no task, no client and no expectations. An observer watches but
does not intervene. Everything Bob does, discovers or creates is meant to come from Bob's own curiosity and agency.
`Universe/Bob-1.md` is the starting text Bob receives.

### 2. Student

**Question:** Is it enough if an LLM knows nothing and creates all of its knowledge itself, a little more with every
task?

### 3. SillyQuestions

**Question:** How do human learning and remembering come about, and how could they be transferred to an AI?

A learning memory for Claude Code: while it works on a task, it asks itself questions and stores the answers it finds
under those questions, together with how they were checked. When a similar task comes up, the same or similar
questions find that knowledge again. See [SillyQuestions/README.md](SillyQuestions/README.md) and the working
hypothesis in [SillyQuestions/HYPOTHESIS.md](SillyQuestions/HYPOTHESIS.md).

### 4. Gambler

**Question:** Can an AI teach itself to trade, just by observing, trying and researching?

An agent looks at live prices of crypto coins every 30 minutes and learns by trial and error, with simulated money: it
asks "what happens if …?", makes a forecast that can turn out wrong, trades on it with every technique it knows, and
looks at the result. Rules that it finds go into the memory of SillyQuestions, where only new forecasts can confirm or
refute them. Whether it learns anything is measured against buy and hold, chance and the base rate. Concept, hypothesis
and design are in [Gambler/README.md](Gambler/README.md).
