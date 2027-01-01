# **Percuss: discussion notes**

Covers the project thread of 27 and 28 December 2026 and the voice call of 29 December 2026\. The call was transcribed by speech recognition, so some of its wording may be wrong.

## **Summary**

Percuss is an idea for a tool that runs against a working system and finds the edge cases and load behavior that normal tests miss. Its value would be in deciding where to look. Load generators and fault injection already exist and would be tools it uses.  
Percuss would get the API schema and a running URL, and its findings would be compared with existing fuzzing. The design of Percuss itself is still open, and nothing has been built.

## **Goal**

> * Build something that works and that Hamed learns from, using his reliability background.  
> * Show it on his profile. Sales and a large number of stars are not the aim.  
> * Understand how it works, instead of only steering an AI that builds it.

## **Why this idea**

### **The production incident**

An AI agent changed an upstream system, which then sent an array of 10,000 items in one of the inputs to a service. The service went down completely. It had worked with its neighboring services for more than 7 years, and nothing in that time had shown that such an input could break it.

### **The gap in normal testing**

Teams already run load tests, stress tests and automated tests. Hamed's point is that it is hard for them to exercise every path that matters, so some inputs and conditions that can break the system stay unknown. He also wants to see how a system behaves under load, such as its latency trend and throughput.

## **Keeping the scope small**

Hamed compared two earlier projects to decide how to start.

| Project | How it started | What happened |
| :---- | :---- | :---- |
| An earlier agent harness that turned work into blueprints and then ran them | A broad plan, with more and more features added through AI | He left it after a week or a bit more. He felt he had guided the AI without contributing much or knowing how it worked. |
| agenttrial | One question: how does code structure change when an agent has no guidance? | It worked, he got good feedback, and the tool grew out of further experiments. |

His concern is that a very large goal could repeat the first case, while some foresight is still useful. Claude's suggestion was to keep the large vision as a direction and begin with one experiment small enough to finish in a weekend.

## **How Percuss could work**

Hamed described an agent equipped with tools such as k6, ApacheBench (ab) and fault injection. Anyone can run those tools today. The improvement would be identifying which areas need testing, which calls to make and which data to send.  
Claude proposed this loop:

> 1. Read whatever is known about the system.  
> 2. Guess where it may be weak, for example "this field is an unbounded array" or "this endpoint probably hits the database hard".  
> 3. Run a small probe to test each guess.  
> 4. Look at response times, errors and memory.  
> 5. Decide what to try next.

The output would be a short report with each guess, the evidence for it and what broke.

### **How much Percuss knows about the system**

Hamed described several levels of difficulty:

> * **Source code available:** Percuss can read the implementation.  
> * **API schema available:** it knows which calls exist and where to start.  
> * **Only a URL:** it has to discover everything itself. He expects this to be very hard and sees it as future work.

## **Proposed first version**

This is Claude's proposal from the call.

> * **Input:** an OpenAPI schema and a running URL.  
> * **Tool:** plain HTTP calls only.  
> * **Measures:** which real failure points it finds, how fast, and how that compares with baseline fuzzing.

Once the loop works over HTTP with an OpenAPI schema, it could be extended in three ways:

> 1. Give it the source code, for more precise guesses.  
> 2. Add load tools such as k6, to study behavior under pressure.  
> 3. Take away the schema, to try the case where only a URL is known.

## **Knowing that something broke**

Crashes are easy to see, but a wrong answer is hard to detect when no test states the right one. The thread covered three approaches:

> * **Rules that must always hold:** for example, stock never goes negative and the same request sent twice does not ship twice.  
> * **Comparing versions:** send the same requests to two implementations and look at where they disagree. This misses bugs that both share.  
> * **Crashes and hangs:** the easiest to detect, but they miss wrong business results.

## **What is settled and what is open**

| Topic | Status |
| :---- | :---- |
| Purpose: find edge cases and load behavior that normal tests miss | Stated by Hamed |
| Percuss runs against a working system | Stated by Hamed |
| The loop of guessing, probing and observing | Proposed by Claude, not yet confirmed |
| Starting with an API schema, a URL and plain HTTP calls | Proposed by Claude, not yet confirmed |
| How to build Percuss so that it can be extended | Open |

Claude's advice changed along the way. In the thread, and early in the call, it favored calling code directly because that is smaller. After Hamed described the production incident, it proposed testing a running service over HTTP.

## **Discussion in order**

### **27 December: first questions**

Hamed opened the topic and asked for context from the earlier reviews. Claude found no description of Percuss in the agenttrial handoff, the repositories or a keyword search of the backlog. It summarized agenttrial and noted that both setups in its latest reviewed run passed all 68 scenarios, so passing no longer separated good code from bad.

### **28 December: what the name suggests**

Hamed asked what the name suggested, given his background and interests. Claude offered four readings:

> 1. **Break the finished code:** search for failures with odd inputs, duplicate or out-of-order events and concurrent updates.  
> 2. **Break the running service:** slow dependencies, lost messages, restarts and traffic spikes.  
> 3. **Break the agent:** wrong or outdated instructions and misleading context.  
> 4. **Break the tests:** plant bugs and see whether the tests catch them.

Claude leaned toward the first. Hamed noted that it would need to run the code. Claude agreed, and explained that the agenttrial retail code can be called directly without a deployed service. It then asked whether to start with direct calls or HTTP.

### **29 December: voice call**

> 1. Hamed explained that he has thought about reliability and breaking systems for a long time, and that he wants to learn by building.  
> 2. He compared the earlier harness with agenttrial and asked for guidance on where to start.  
> 3. Claude suggested one small experiment, such as injecting a fault and checking whether retries hold up.  
> 4. Hamed liked the small scope but questioned the goal, since the value of good retries is already well known. He described Percuss as a way to examine a system, not as an experiment, and told the story of the production incident.  
> 5. Hamed said the main improvement is identifying what to test, and described the levels of knowledge about a system. He asked where to start so that it can be extended.  
> 6. Claude proposed the loop and the first version described above. Hamed then asked for these notes.

## **The engine**

Added after the voice call of 29 December, from 16:09 Berlin time. Hamed asked what to build, how AI would be used, which existing tools help and whether to write them again. He saw the main challenge as producing hypotheses, listing them, probing them, reporting and recording them. Below is Claude's recommendation. Hamed said he likes it.

### **Reuse existing tools**

Do not rewrite what already exists. Percuss's own code should be the hypothesis engine, which calls these tools to run probes. The tools have not yet been tried for this project.

* Schemathesis: generates test cases from an OpenAPI schema.  
* RESTler (Microsoft): stateful API fuzzing.  
* EvoMaster: search-based API testing.  
* k6: load testing.  
* Toxiproxy: fault injection.

### **The hypothesis record**

Each hypothesis is a stored record, much as a run is in agenttrial. It holds:

1. The claim, for example "the items array is unbounded".  
2. Where the suspicion came from, such as the schema or an earlier response.  
3. The probe planned to test it, with a budget.  
4. What came back: latency, errors and memory.  
5. A verdict of confirmed, refuted or unclear, plus any follow-up hypotheses.

### **What the AI does and what plain code does**

The AI generates and ranks hypotheses and designs probes. Plain code runs the probes, takes the measurements and writes the ledger of records, so that runs can be replayed. The report is a view of that ledger.  
Suggested next step: sketch the fields of the hypothesis record.

### **Where hypotheses come from**

Hamed asked whether Percuss relies only on the AI for hypotheses. Claude advised against it, since it would be hard to tell what was missed and the guesses would differ between runs. The sources would be:

* Rules over the schema, for example arrays with no maximum size, strings with no length limit, or no pagination.  
* A library of known failure patterns, such as the 10,000 item incident. It grows as more runs confirm root causes.  
* Evidence from earlier probes, such as responses that slow down as the input grows.

The AI combines these with whatever is known about the service (black box, API or code), adds guesses no rule would find, and sets priorities. A possible experiment is to compare rules alone with rules plus AI.

### **The loop: plan, run, review**

Hamed does not want the AI to run the probes. The AI lists and prioritizes hypotheses and creates tasks. A separate runner executes them and reports. The AI then reviews the results and decides what to stop and what to examine further.

### **An honest "not found"**

When nothing shows up, record it as not found, with what was tried, at what load and with which inputs. The tooling or expertise may have been too weak, so it can be reopened later.

### **Drilling down from a signal**

A first signal such as high latency is too general. Narrow it down by endpoint, then request rate, then input type and size, until there is a small case that reproduces it and points to the cause. Each split is a new child hypothesis, and tasks can run separately on different branches.

## **Next steps**

> 1. Hamed confirms or changes the proposed first version.  
> 2. Write down what result would show that Percuss does better than existing fuzzing, before building it.
