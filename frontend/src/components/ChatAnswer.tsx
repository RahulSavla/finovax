import { memo } from 'react'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import './ChatAnswer.css'

// Replies can include text from uploaded documents. Render formatting only.
// Source links and document previews are handled separately by ChatPage.
const formatting = [
  'p', 'br', 'strong', 'em', 'del', 'ul', 'ol', 'li', 'blockquote', 'hr',
  'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'pre', 'code',
  'table', 'thead', 'tbody', 'tr', 'th', 'td',
]

export const ChatAnswer = memo(function ChatAnswer({ text }: { text: string }) {
  return (
    <div className="chat-answer">
      <Markdown
        remarkPlugins={[remarkGfm]}
        allowedElements={formatting}
        unwrapDisallowed
        components={{
          table: ({ children }) => (
            <div className="overflow-x-auto">
              <table>{children}</table>
            </div>
          ),
        }}
      >
        {text}
      </Markdown>
    </div>
  )
})
