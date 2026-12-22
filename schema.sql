PRAGMA foreign_keys = ON;

CREATE TABLE teachers (teacher_id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE classes  (class_id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE rooms    (room_id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE,
                       room_type TEXT NOT NULL CHECK (room_type IN ('CLASSROOM','LAB')));
CREATE TABLE periods  (period_id INTEGER PRIMARY KEY, start_hr INTEGER NOT NULL, end_hr INTEGER NOT NULL);

-- UNIQUE constraints make the database itself reject clashes
CREATE TABLE timetable (
  entry_id     INTEGER PRIMARY KEY,
  period_id    INTEGER NOT NULL REFERENCES periods,
  class_id     INTEGER NOT NULL REFERENCES classes,
  subject      TEXT NOT NULL,
  session_type TEXT NOT NULL CHECK (session_type IN ('LECTURE','LAB')),
  teacher_id   INTEGER NOT NULL REFERENCES teachers,
  room_id      INTEGER NOT NULL REFERENCES rooms,
  status       TEXT NOT NULL DEFAULT 'SCHEDULED'
               CHECK (status IN ('SCHEDULED','CHANGED','UNFIXED')),
  UNIQUE (period_id, teacher_id),
  UNIQUE (period_id, class_id),
  UNIQUE (period_id, room_id)
);

CREATE TABLE teacher_free (teacher_id INTEGER REFERENCES teachers, period_id INTEGER REFERENCES periods,
                           PRIMARY KEY (teacher_id, period_id));
CREATE TABLE room_free    (room_id INTEGER REFERENCES rooms, period_id INTEGER REFERENCES periods,
                           PRIMARY KEY (room_id, period_id));

CREATE TABLE disruptions (
  disruption_id INTEGER PRIMARY KEY,
  message       TEXT NOT NULL,
  resource_type TEXT NOT NULL CHECK (resource_type IN ('TEACHER','ROOM')),
  resource_id   INTEGER NOT NULL,
  from_hr       INTEGER NOT NULL,
  to_hr         INTEGER NOT NULL DEFAULT 24,
  created_at    TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE change_log (
  change_id     INTEGER PRIMARY KEY,
  disruption_id INTEGER NOT NULL REFERENCES disruptions,
  entry_id      INTEGER NOT NULL REFERENCES timetable,
  field         TEXT NOT NULL,
  old_value     TEXT,
  new_value     TEXT,
  reason        TEXT NOT NULL
);

INSERT INTO teachers VALUES (1,'Patil'),(2,'Kulkarni'),(3,'Joshi'),(4,'Deshmukh');
INSERT INTO classes  VALUES (1,'SY-A'),(2,'SY-B');
INSERT INTO rooms    VALUES (1,'301','CLASSROOM'),(2,'302','CLASSROOM'),(3,'303','CLASSROOM'),
                            (4,'Lab 1','LAB'),(5,'Lab 2','LAB');
INSERT INTO periods  VALUES (1,10,11),(2,11,12),(3,12,13);

INSERT INTO timetable (period_id,class_id,subject,session_type,teacher_id,room_id) VALUES
 (1,1,'DSA','LECTURE',1,1),
 (2,1,'DBMS Lab','LAB',2,5),
 (2,2,'DSA','LECTURE',1,2),
 (3,2,'Maths','LECTURE',3,2);

INSERT INTO teacher_free VALUES (3,1),(3,2),(4,2),(4,3),(2,3);
INSERT INTO room_free    VALUES (3,1),(3,2),(3,3),(4,3);
