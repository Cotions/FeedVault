import { useEffect, useId, useRef, useState } from "react";
import { personOptions } from "../lib/people";
import Icon from "./Icon";
import PersonAvatar from "./PersonAvatar";

/* Who a link goes to: a search field over an open list (not a dropdown:
   the list is the point), "No person (Unsorted)" and the recent people on
   top, everyone below. The arrows move the highlight, Enter picks it, a
   click picks the one clicked. Escape is left to the dialog around it.

   Props: people (as /api/people gives them), recent ([{ id, name }]),
   active (the highlighted option, { key, person }; null: the first),
   onActive(option), onPick(option), inputRef, label, disabled, none
   (false: no "No person" choice, for links that have none already),
   autoFocus, chosen (false: nothing is highlighted, and Enter picks
   nothing, until the arrows, typing or a click choose), create (a name
   typed that is nobody's offers "Create …": an option { key: "create",
   create: name } that the caller makes the person of), suggested ({ id,
   name, match }: the person a link's address names, first under
   "Suggested" with "Matches @handle", while nothing is typed) */
export default function PersonPicker({
  people, recent, active, onActive, onPick, inputRef, label = "Person", disabled = false, none = true, autoFocus = false,
  chosen = true, create = false, suggested = null,
}) {
  const [query, setQuery] = useState("");
  const listRef = useRef(null);
  const listId = useId();
  const options = withSuggested(personOptions(people, recent, query, { none, create }), suggested, people, query);
  const at = chosen ? Math.max(0, options.findIndex(o => o.key === active?.key)) : -1;

  // The highlight stays in view as the arrows move it through a long list.
  useEffect(() => {
    listRef.current?.querySelector(`[data-index="${at}"]`)?.scrollIntoView({ block: "nearest" });
  }, [at]);

  function type(value) {
    setQuery(value);
    onActive(withSuggested(personOptions(people, recent, value, { none, create }), suggested, people, value)[0] ?? null);
  }

  function onKeyDown(e) {
    if (e.nativeEvent.isComposing) return;      // an input method's own keys
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const next = e.key === "ArrowDown" ? Math.min(options.length - 1, at + 1) : Math.max(0, at - 1);
      if (options[next]) onActive(options[next]);
    } else if (e.key === "Enter") {
      e.preventDefault();                       // not the form's own submit as well
      if (options[at]) onPick(options[at]);
    }
  }

  const firstRest = options.findIndex(o => o.person && !o.recent && !o.match);
  const firstRecent = options.findIndex(o => o.recent);
  const matched = options.filter(o => o.person).length;
  return (
    <div className="person-pick">
      <input
        ref={inputRef}
        type="text"
        className="person-pick-input"
        role="combobox"
        aria-label={label}
        aria-expanded="true"
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={options[at] ? `${listId}-${at}` : undefined}
        placeholder={create ? "Search or create a person…" : "Search people…"}
        autoComplete="off"
        spellCheck={false}
        value={query}
        disabled={disabled}
        autoFocus={autoFocus}
        onChange={e => type(e.target.value)}
        onKeyDown={onKeyDown}
      />
      <ul ref={listRef} className="person-pick-list" id={listId} role="listbox" aria-label={label} tabIndex={-1}>
        {query.trim() && !matched && !options.some(o => o.create) && <li className="picker-empty" role="presentation">No person matches “{query.trim()}”</li>}
        {!query.trim() && !none && !matched && people && (
          <li className="picker-empty" role="presentation">{create ? "No people yet: type a name to create one" : "No people yet"}</li>
        )}
        {options.map((o, i) => (
          <PickRow key={o.key} o={o} i={i} listId={listId} active={i === at} onPick={onPick} disabled={disabled}
                   head={!query.trim() && (o.match ? "Suggested" : i === firstRecent ? "Recent"
                     : i === firstRest && i > 0 ? (firstRecent >= 0 || options[0]?.match ? "Everyone else" : "Everyone") : null)} />
        ))}
      </ul>
    </div>
  );
}

/* The suggested person first (out of the recent ones and everyone else),
   while nothing is typed: an option { key, person, match }. */
function withSuggested(options, suggested, people, query) {
  if (!suggested || query.trim()) return options;
  const person = (people || []).find(p => p.id === suggested.id) || { id: suggested.id, name: suggested.name, accounts: [] };
  const key = `person:${person.id}`;
  return [{ key, person, match: suggested.match }, ...options.filter(o => o.key !== key)];
}

function PickRow({ o, i, listId, active, onPick, disabled, head }) {
  return (
    <>
      {head && <li className="person-pick-head" role="presentation">{head}</li>}
      <li
        id={`${listId}-${i}`}
        data-index={i}
        role="option"
        aria-selected={active}
        aria-disabled={disabled || undefined}
        className={`person-pick-option${active ? " is-active" : ""}${o.person ? "" : o.create ? " is-create" : " is-none"}`}
        title={o.person ? o.person.name : o.create ? `A new person named ${o.create}` : undefined}
        onMouseDown={e => e.preventDefault()}
        onClick={() => { if (!disabled) onPick(o); }}
      >
        {o.person ? <><PersonAvatar person={o.person} size="chip" />{o.person.name}
          {o.match && <span className="person-pick-match dim">Matches {o.match}</span>}</>
          : o.create ? <><Icon name="plus" size={14} />Create “{o.create}”</> : "No person (Unsorted)"}
      </li>
    </>
  );
}
