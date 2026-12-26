import Link from "next/link";

/** A grid of link cards. `items` is a list of [title, href, one-line description]. */
export const Cards = ({ items }) => (
  <div className="cards">
    {items.map(([title, href, text]) => (
      <Link key={href} href={href}>
        <b>{title}</b>
        <span>{text}</span>
      </Link>
    ))}
  </div>
);
