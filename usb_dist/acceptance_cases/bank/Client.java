public class Client {
    public static void main(String[] args) {
        BankAccount a = new BankAccount(100);
        a.deposit(25);
        assert a.getBalance() == 125;
        boolean rejected = false;
        try { a.deposit(0); } catch (IllegalArgumentException expected) { rejected = true; }
        assert rejected;
        rejected = false;
        try { a.deposit(-5); } catch (IllegalArgumentException expected) { rejected = true; }
        assert rejected;
        assert a.getBalance() == 125;
        System.out.println("BANK OK");
    }
}
