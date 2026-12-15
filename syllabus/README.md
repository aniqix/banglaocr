# Syllabus files (edit freely)

One file per subject paper. The OCR uses them to tag every question with chapter / topic / subtopic.
Chapters follow the NCTB textbooks; **topics and subtopics are a draft**: fix them to match the books you use.

Format:
```
subject: <id> | <Bangla name> | <level SSC/HSC> | <English name>
aliases: <words printed in the book's running header that identify this subject>, ...
1 <chapter name>
  - <topic name>: <subtopic>; <subtopic>; ...
  - <topic name without subtopics>
2 <next chapter>
```
IDs in the JSON are built from the subject id and positions (`hsc_physics_1/c4/t2/s1`) and the names are stored
next to them, so adding topics at the end of a chapter keeps old IDs valid. Re-ordering changes IDs.
