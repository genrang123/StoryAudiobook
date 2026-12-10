import React from "react";

export function DialogUncertainItemsList({ items = [] }) {
  return (
    <>
      {items.map((item, index) => (
        <li key={(item && item.key) || `uncertain-${index}`}>
          {typeof item === "string" ? item : ((item && item.text) || "")}
        </li>
      ))}
    </>
  );
}
