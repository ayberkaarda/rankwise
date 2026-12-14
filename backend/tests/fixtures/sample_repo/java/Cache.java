package sample;

/**
 * A cache with a limit.
 */
@Deprecated
public class Cache<K, V> implements Store<K> {
  private final int limit;

  public Cache(int limit) {
    this.limit = limit;
  }

  Cache() {
    this(10);
  }

  // Looks a value up.
  @Override
  public V get(@Nullable K key) {
    return null;
  }

  interface Listener {
    void evicted(Object key);

    default void cleared() {}
  }

  enum Policy {
    LRU,
    FIFO;

    boolean ordered() {
      return true;
    }
  }

  record Entry(String key) {
    Entry {
      key = key.trim();
    }
  }
}
