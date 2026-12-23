# 30 questions, one browser agent

A Google Form that shows how fast BROWSKI thinks and types: 15 single choice, 4 multiple choice,
3 lists and 8 typed answers, all required. 22 questions are scored by Google itself.

## Create it

1. Open <https://script.new>, replace everything there with [create-form.gs](create-form.gs) and
   press **Run**. Google asks once for access to your forms.
2. Open the “Edit it” address from the log, then **Settings**:
   - Release marks: **Immediately after each submission**
   - Missed questions: **on**, Point values: **on**

   A script cannot change these. Without them nobody sees the score.

## Run it

Open the form, open the BROWSKI side panel and send:

> Answer all 30 questions in this form, submit it and tell me the score.

Every run adds a response. Delete them under **Responses** in the form.
