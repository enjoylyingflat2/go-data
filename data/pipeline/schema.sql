PRAGMA foreign_keys = ON;
CREATE TABLE players(id TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE tournaments(id TEXT PRIMARY KEY, name TEXT NOT NULL, tier TEXT NOT NULL);
CREATE TABLE player_aliases(player TEXT REFERENCES players, name TEXT, language TEXT, source TEXT,
                            confirmed INTEGER NOT NULL, PRIMARY KEY(player,name,language,source));
CREATE TABLE tournament_aliases(tournament TEXT REFERENCES tournaments, name TEXT, language TEXT,
                                source TEXT, confirmed INTEGER NOT NULL, PRIMARY KEY(tournament,name,language,source));
CREATE TABLE editions(id TEXT PRIMARY KEY, tournament TEXT REFERENCES tournaments, number INTEGER, site_id TEXT);
CREATE TABLE games(id TEXT PRIMARY KEY, date TEXT, edition TEXT REFERENCES editions, round TEXT,
                   first TEXT REFERENCES players, second TEXT REFERENCES players, black TEXT REFERENCES players,
                   white TEXT REFERENCES players, winner TEXT REFERENCES players, result TEXT, status TEXT);
CREATE TABLE observations(id INTEGER PRIMARY KEY, source TEXT, url TEXT NOT NULL, fetched_at TEXT NOT NULL,
                          raw TEXT NOT NULL, game TEXT REFERENCES games);
CREATE TABLE windows(edition TEXT REFERENCES editions, start TEXT, end TEXT, stage TEXT,
                     observation INTEGER REFERENCES observations);
CREATE TABLE unmatched(observation INTEGER REFERENCES observations, kind TEXT, name TEXT, candidates TEXT);
CREATE TABLE conflicts(game TEXT REFERENCES games, details TEXT);
CREATE TABLE runs(at TEXT PRIMARY KEY, status TEXT, summary TEXT);
