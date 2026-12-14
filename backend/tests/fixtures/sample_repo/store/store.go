// Package store keeps values.
package store

// ErrMissing has no chunk of its own.
var ErrMissing = errors.New("missing")

// Store keeps values by key.
type Store[T any] struct {
	items map[string]T
}

type (
	// Reader reads values.
	Reader interface {
		// Read returns one value.
		Read(key string) (string, error)
		Close() error
	}

	ID int
	Alias = string
)

// New returns an empty store.
func New[T any]() *Store[T] {
	return &Store[T]{items: map[string]T{}}
}

// Get returns the value of a key.
func (s *Store[T]) Get(key string) (T, error) {
	find := func() T { return s.items[key] }
	return find(), nil
}

func (ID) String() string { return "id" }
