public class CounterTest {
    public static void main(String[] args) {
        Counter counter = new Counter();
        assert counter.increment(0) == 1;
        assert counter.increment(5) == 6;
        assert counter.increment(-1) == 0;
        System.out.println("REPAIR OK");
    }
}
