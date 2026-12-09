# Shortlist: Design

https://job-agent-618351900593.us-east1.run.app/

## User story

As a soon to be graduated international student with a deadline before my visa expires, I want to quickly find a good job, with a correct salary, that could also sponsor me long-term, but I want to find the perfect opportunity, find the right contacts and their email to avoid having my resume lost among the others so that I can find a job quickly, perfectly targeted and reach out to the hiring managers to highlight my profile directly.

## Design

- *Your input*: In a given form, you enter/confirm information about yourself.

- *Guardrail*: Confidential info (emails, phone nb) are hidden by the agent before the model sees it.

- *Read*: The agent looks for LinkedIn public job search online without login, then it hard filters in code the essential information: city, date of publishing, work type, years of xp, excluded companies/sectors and sentences like "will not sponsor". 15 descriptions are read max and it keeps a memory to skip already seen offers.

- *Scoring*: Gemini then gives 5 scores on resume match (35 pts), role (25), sector (20), salary (10), language (10) and a clear reason for the score. this total is computed in code, not computed by the model to avoid math errors. It calls "favorites" the ones with score higher than 75pts, 5 opportunities max or the 2 best ones "below threshold".

- *Parallel fan-out*: There is one sub-agent per opportunity that does research.

- *Read*: Search with Gemini as an extraction agent for names of hiring managers. A name is kept if a Google source confirms it. We keep only 2 contacts (hiring manager, recruiter), we exclude C-levels.

- *Read*: With free API on Tomba, it looks up one email per company, to reuse the format for each contact.

- *The generator/critic*: Writes one LinkedIn note and one email per contact. Code check the length of the note according to the subscription to LK premium or not and forbids words like "calls". Then the critic agent looks at the texts and checks that nothing is invented outside of the CV, nothing is too generic and check the user's tone/rules are respected if filled in the form. It takes 3 rounds max.

- *Write*: Creates one tracker per user in Cloud Storage (already seen opportunities, opportunities, contacts, drafts, to-do list for the user) and it creates an Excel export following a design template.

- *Human-in-the-loop*: Nothing is sent without the user's approval first. Only approved messages make it to the list. 

- *Chat agent*: OpenAI Agents SDK has 8 different tools, they take action the tracker through the RunContext.

Choices explained: 
- Needed to use LinkedIn without login because there is a risk on the user's account and it's blocked anyways. 
- Each user gets its own tracker and Excel instead of GG sheets because Columbia blocked the access (I can only use it on my personal agent).

Concepts: structured output, human-in-the-loop, guardrails, RunContext, parallel fan-out, generator / critic, memory across sessions 

## Evaluation

*What I did while building*: I tested myself the agent with my resume, then I adapted every missing and failed detail. For example, as I speak French, I realized that the score was biased on languages and poor opportunities based on my profile were kept just because French was a plus in the description, skills were invented in the emails or the messages were too "AI-written". 

To test it otherwise, I would: 
- Look at 20 real LinkedIn recent opportunities (without login, because some are only visible once logged in), I would label them good or bad myself. 
- Then, I would compare the agent's top 5 on the same criterias, same dates and create automatic checks of the messages to look for the length, content, tone, etc.

## Token cost

Per run: We have approximately 150K tokens in total as we are scoring 10 offers, finding contacts, writing about 12 messages with critic.

It is about $0.07 per run in Gemini tokens and Google search/ Tomba website are free at this scale (5,000 searches a month/ 5 Tomba requests a day and a limit of 25 per month).

I used this for the estimate: 

Google Cloud. (2026). Cost of building and deploying AI models in Agent Platform. Retrieved December 7, 2026, from https://cloud.google.com/gemini-enterprise-agent-platform/generative-ai/pricing

## Metrics

If many users used it, I would track:

- the quality or the drafts by looking at the ratio of drafts approved by the user.
- the usability by looking at the ratio of marked "applied" and recruiter replied rate if I had the info somehow.
- the reliability by looking at the running time, the LinkedIn errors and the ratio of runs with no favorite offers. Also, the number of contacts/emails found per opportunity and number of Tomba credit used.
- the cost: I'd look at the cost per run.

## Risks

What I was least sure would work is finding the right contacts without a LinkedIn session, but it worked for some opportunities, and I fixed the issue with the invented URLs so it is good enough without a log in.

I didn't think it could find enough emails with the API, because of the free plan's limit, but with my constraint of finding only one email per company, it is better! Also, if people have the drafts and names/positions, then can finish on their own. 

I was not sure that an LLM could do a right scoring, at first it scored poorly because of the language of the candidate, even if not mentioned in the description but I fixed it by making the model quote an offer and checking in the code that the quote was there.

I was not sure that LinkedIn could accept the request of a Google Cloud server but it worked with 1/2 requests blocked and some unreadable. I retried then and fixed it by skipping unreadable ones and giving 150 seconds time limit to keep it under 5 min.


